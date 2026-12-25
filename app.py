import html
import logging
import os
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit, unquote

from ddgs import DDGS
from ddgs.exceptions import DDGSException
from tldextract import TLDExtract
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from response_writer import english_name, write_answer, PersonNotEstablished
from page_text import fetch_passages, rank_passages
from retrieval import tokens, contains_phrase, name_quality, bm25_scores, STRONG_NAME
from person_profiles import person_signal, authority_bonus, generic_people_index
from snapshots import SnapshotCache, cache_key
from name_correction import suggest_name
from freshness import publication_date, recency_bonus, near_duplicate


FRONTEND = Path(__file__).resolve().parent / "frontend" / "dist"
MODEL_URL = os.getenv("MODEL_URL", "http://127.0.0.1:8011/v1").rstrip("/")
MODEL_NAME = os.getenv("MODEL_NAME", "qwen-local")
SEARCH_BACKEND = os.getenv("SEARCH_BACKEND", "yahoo")
SEARCH_SNAPSHOTS = SnapshotCache()
REPORT_SNAPSHOTS = SnapshotCache(stale_ttl=300)
EVIDENCE_SNAPSHOTS = SnapshotCache(stale_ttl=300)
NAME_SNAPSHOTS = SnapshotCache(ttl=3600, stale_ttl=3600)
EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.I)
PHONE = re.compile(r"(?<!\w)(?:\+?\d[ .()-]*){9,15}(?!\w)")
log = logging.getLogger("miani.retrieval")
logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("primp").setLevel(logging.WARNING)
logging.getLogger("ddgs").setLevel(logging.WARNING)
domain_parts = TLDExtract(suffix_list_urls=())

app = FastAPI(title="MiAni")
app.mount("/static", StaticFiles(directory=FRONTEND / "static", check_dir=False), name="static")


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=3, max_length=80)
    alias: str = Field(default="", max_length=80)
    affiliation: str = Field(default="", max_length=80)
    field: str = Field(default="", max_length=80)

    @field_validator("name", "alias", "affiliation", "field")
    @classmethod
    def validate_text(cls, value: str) -> str:
        value = " ".join(value.split())
        if value and (not any(c.isalpha() for c in value) or EMAIL.search(value) or PHONE.search(value)):
            raise ValueError("Search fields must contain words and exclude contact details.")
        return value

    @field_validator("name", "alias")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if value and len(tokens(value)) < 2:
            raise ValueError("Enter at least two parts of the name.")
        return value


class Source(BaseModel):
    id: int
    title: str
    url: str
    domain: str
    snippet: str
    matched_hints: list[str] = Field(default_factory=list)
    name_match: float = 0
    score: float = 0
    summary_eligible: bool = False
    person_signal: int = 0
    published_at: str | None = None


class Evidence(BaseModel):
    source_id: int
    passage_id: int
    quote: str


class Claim(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    source_ids: list[int] = Field(min_length=1, max_length=3)
    evidence: list[Evidence] = Field(default_factory=list)


def canonical_url(url: str) -> str:
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid", "msclkid"}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", urlencode(query), ""))


def diversify(sources: list[Source], limit: int = 5, per_site: int = 2) -> list[Source]:
    """Preserve relevance order; cap each website only after scoring."""
    counts = Counter()
    chosen = []
    for source in sources:
        if counts[source.domain] >= per_site:
            continue
        chosen.append(source)
        counts[source.domain] += 1
        if len(chosen) >= limit:
            break
    return chosen


def clean_text(value: str, limit: int) -> str:
    value = html.unescape(re.sub(r"</?(?:b|strong|em|span|mark)\b[^>]*>", "", value, flags=re.I))
    value = PHONE.sub("[…]", EMAIL.sub("[…]", value))
    value = "".join(c for c in value if unicodedata.category(c) != "Cf")
    return " ".join(value.split())[:limit]


def source_from_hit(hit: dict) -> Source | None:
    try:
        parsed = urlsplit(hit.get("href") or hit.get("url") or "")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
            return None
    except (TypeError, ValueError):
        return None
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"} or "." not in parsed.hostname:
        return None
    if parsed.hostname.endswith('wikipedia.org'):
        page = unquote(parsed.path).split('/wiki/')[-1].casefold()
        if page.startswith(('talk:', 'user:', 'category:', 'file:', 'template:', 'wikipedia:',
                            'שיחה:', 'משתמש:', 'קטגוריה:', 'קובץ:', 'תבנית:', 'ויקיפדיה:')):
            return None
    domain = domain_parts(parsed.hostname).top_domain_under_public_suffix or parsed.hostname
    return Source(
        id=0,
        title=clean_text(hit.get("title", "") or parsed.hostname, 160),
        url=urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")),
        domain=domain,
        snippet=clean_text(hit.get("body", "") or "", 430),
        published_at=publication_date(hit.get("date")),
    )


def search_queries(request: SearchRequest, translated: str = "") -> list[str]:
    names = list(dict.fromkeys(n for n in (request.name, request.alias, translated) if n))
    hints = [hint for hint in (request.affiliation, request.field) if hint]
    queries = []
    for name in names:
        if hints:
            queries.append(" ".join(f'"{value}"' for value in [name, *hints]))
        queries.extend([f'"{name}"', name, f'{name} {"ויקיפדיה" if re.search(r"[א-ת]", name) else "Wikipedia"}'])
    # Always cover the original unquoted name before translations/biography
    # expansions can exhaust the bounded provider budget. Ranking still checks
    # that the full name matches; unquoted search does not relax that filter.
    priority = [request.name]
    priority += [q for q in queries if q.count('"') > 2]
    priority += [f'"{name}"' for name in names]
    priority += [f'{name} {"ביוגרפיה" if re.search(r"[א-ת]", name) else "biography"}' for name in names]
    priority += queries
    return list(dict.fromkeys(priority))


def search_web(request: SearchRequest, translated: str = "") -> list[Source]:
    if os.getenv("MIANI_CACHE_ENABLED", "1") == "0":
        return _search_web(request, translated)
    key = cache_key([request.model_dump(), translated, SEARCH_BACKEND])
    result, _ = SEARCH_SNAPSHOTS.load(key, lambda: _search_web(request, translated))
    return result


def _search_web(request: SearchRequest, translated: str = "") -> list[Source]:
    found = {}
    raw_count = 0
    dedup_count = 0
    successes = 0
    started = time.monotonic()
    attempts = 0
    query_limit = 8
    time_budget = 20

    def collect(search, queries, backend=SEARCH_BACKEND, news=False):
        nonlocal raw_count, dedup_count, successes, attempts
        for index, query in enumerate(queries, 1):
            if attempts >= query_limit or time.monotonic() - started >= time_budget:
                break
            region = "il-he" if re.search(r"[א-ת]", query) else "us-en"
            hits = None
            for attempt in range(2):
                if attempts >= query_limit or time.monotonic() - started >= time_budget:
                    break
                attempts += 1
                try:
                    if news:
                        hits = list(search.news(query, max_results=15, region=region))
                    else:
                        hits = list(search.text(query, max_results=15, region=region, backend=backend))
                    break
                except (DDGSException, OSError, TimeoutError) as exc:
                    log.warning("DDGS query %s attempt %s failed: %s", index, attempt + 1, type(exc).__name__)
                    if str(exc).strip().casefold() == "no results found.":
                        hits = []
                        break
                    if attempt == 0:
                        time.sleep(0.3)
            if hits is None:
                continue
            successes += 1
            raw_count += len(hits)
            for hit in hits:
                source = source_from_hit(hit)
                if source and source.snippet:
                    key = canonical_url(source.url)
                    if key not in found:
                        found[key] = source.model_copy(update={"url": key})
                    elif source.published_at and not found[key].published_at:
                        found[key] = found[key].model_copy(update={"published_at": source.published_at})
            dedup_count = len(found)

    with DDGS(timeout=5) as search:
        queries = search_queries(request, translated)
        collect(search, queries[:2])
        names = [tokens(n) for n in (request.name, request.alias, translated) if n]
        def matching_domains():
            return {s.domain for s in found.values() if not generic_people_index(s.title, s.snippet, s.url) and any(
                name_quality(words, name) >= STRONG_NAME for words in (tokens(s.title), tokens(s.snippet)) for name in names)}
        # Reserve calls for an independent index before spending the entire
        # budget on variants at a provider that may be returning empty pages.
        if len(matching_domains()) < 3 and SEARCH_BACKEND != 'brave,mojeek,startpage':
            collect(search, queries[:2], backend='brave,mojeek,startpage')
        news_query = f"{request.name} חדשות" if re.search(r"[א-ת]", request.name) else f"{request.name} news"
        collect(search, [news_query], news=True)
        if not any(s.domain.endswith("wikipedia.org") for s in found.values()):
            collect(search, [f'"{request.name}"'], backend="wikipedia")
        collect(search, queries[2:])
        domains = matching_domains()
        if len(domains) < 3:
            extra = [f"{name} {suffix}" for name in dict.fromkeys(n for n in (request.name, request.alias, translated) if n)
                     for suffix in (("ראיון", "חדשות", "אתר רשמי") if re.search(r"[א-ת]", name)
                                    else ("interview", "news", "official site"))]
            collect(search, [q for q in extra if q not in search_queries(request, translated)])
        # A broad web index must run before encyclopaedic fallback. DDGS's
        # multi-backend aggregation can finish with sparse Wikipedia results
        # while the ordinary-name results from the web provider are omitted.
        if not domains and attempts < query_limit and time.monotonic() - started < time_budget:
            collect(search, [f'"{request.name}"'], backend='wikipedia')
    results = list(found.values())
    log.info("retrieval after_ddgs=%s after_url_dedup=%s elapsed=%.2f attempts=%s",
             raw_count, dedup_count, time.monotonic() - started, attempts)
    if not found and not raw_count:
        log.warning("DDGS returned no results across all queries")
    if not successes:
        raise HTTPException(502, "מנוע החיפוש אינו זמין כרגע. אפשר לנסות שוב בעוד רגע.")
    return results


def rank_sources(request: SearchRequest, sources: list[Source], translated: str = "", *, limit=5) -> list[Source]:
    names = [tokens(n) for n in (request.name, request.alias, translated) if n]
    hints = [(hint, tokens(hint)) for hint in (request.affiliation, request.field) if hint]
    query = " ".join((request.name, request.alias, translated, request.affiliation, request.field))
    scores = bm25_scores([f"{s.title} {s.snippet}" for s in sources], query)
    # Wikipedia can provide a soft disambiguation signal when no context was
    # entered. Never use it as a hard filter or infer identity from it alone.
    anchors = set()
    if not hints:
        stop = set("the a an is was and of in to for he she on his her from with "
                   "הוא היא של את על עם היה הייתה גם או".split())
        for candidate in sources:
            if not candidate.domain.endswith("wikipedia.org"):
                continue
            if not any(name_quality(tokens(candidate.title), name) >= STRONG_NAME for name in names):
                continue
            if person_signal(candidate.title, candidate.snippet, [request.name, request.alias, translated]) <= 0:
                continue
            excluded = stop | {word for name in names for word in name}
            words = [word for word in tokens(candidate.snippet) if len(word) > 2 and word.isalpha() and word not in excluded]
            anchors = {word for word, _ in Counter(words).most_common(8)}
            if anchors:
                break
    ranked = []
    for source, bm25 in zip(sources, scores):
        if generic_people_index(source.title, source.snippet, source.url):
            continue
        human = person_signal(source.title, source.snippet, [request.name, request.alias, translated])
        if human < 0:
            continue
        title, snippet = tokens(source.title), tokens(source.snippet)
        quality = max((name_quality(words, name) for words in (title, snippet) for name in names), default=0)
        if not quality:
            continue
        matched = [hint for hint, phrase in hints if contains_phrase(title, phrase) or contains_phrase(snippet, phrase)]
        eligible = quality >= STRONG_NAME and len(matched) == len(hints)
        title_quality = max((name_quality(title, name) for name in names), default=0)
        hebrew_bonus = 0.25 if re.search(r"[א-ת]", request.name) and re.search(r"[א-ת]", source.title) else 0
        score = (bm25 + 3 * len(matched) + 2 * quality + title_quality + max(human, 0)
                 + authority_bonus(source.url) + hebrew_bonus
                 + (recency_bonus(source.published_at) if quality >= STRONG_NAME else 0)
                 + (0.8 * len(anchors.intersection(title + snippet)) / len(anchors) if anchors else 0))
        ranked.append(source.model_copy(update={"score": score, "name_match": quality,
                                               "matched_hints": matched, "summary_eligible": eligible, "person_signal": human}))
    ranked.sort(key=lambda s: (not s.summary_eligible, -s.score, canonical_url(s.url)))
    log.info("after_name_filter=%s eligible=%s", len(ranked), sum(s.summary_eligible for s in ranked))
    return [s.model_copy(update={"id": i}) for i, s in enumerate(diversify(ranked, limit, 3 if limit > 5 else 2), 1)]


def compose_answer(request: SearchRequest, sources: list[Source], passages: list[tuple[int, str]]) -> list[Claim] | None:
    by_source = {source.id: source for source in sources}
    evidence = [{"id": i, "title": by_source[source_id].title, "excerpt": text,
                 "name_match": by_source[source_id].name_match,
                 "published_at": by_source[source_id].published_at}
                for i, (source_id, text) in enumerate(passages, 1)]
    passage_sources = {i: source_id for i, (source_id, _) in enumerate(passages, 1)}
    context = " ".join((request.alias, request.affiliation, request.field)).strip()
    findings = write_answer(request.name, evidence, MODEL_URL, MODEL_NAME, context=context)
    if findings is None:
        return None
    return [
        Claim(
            text=clean_text(finding.sentence, 500),
            source_ids=list(dict.fromkeys(passage_sources[citation.source_id] for citation in finding.citations)),
            evidence=[Evidence(source_id=passage_sources[c.source_id], passage_id=c.source_id,
                               quote=clean_text(c.evidence, 1500)) for c in finding.citations],
        )
        for finding in findings
    ]


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    index = FRONTEND / "index.html"
    if not index.is_file():
        raise HTTPException(503, "Build the React frontend with npm ci and npm run build in frontend/.")
    return FileResponse(index, headers={"Cache-Control": "no-cache"})


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "revision": os.getenv("RAILWAY_GIT_COMMIT_SHA", "local")[:12]}


@app.post("/api/search")
def run_search(request: SearchRequest, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    key = cache_key([request.model_dump(), MODEL_URL, MODEL_NAME, SEARCH_BACKEND,
                     bool(os.getenv("GROQ_API_KEY")), "spelling-freshness-v1"])
    if os.getenv("MIANI_CACHE_ENABLED", "1") == "0":
        return build_report(request)
    result, state = REPORT_SNAPSHOTS.load(
        key, lambda: build_report(request),
        acceptable=lambda value: value.get("status") == "summarized" and bool(value.get("claims")),
        stale_on_error=False,
    )
    response.headers["X-Result-Cache"] = state
    return result


def build_report(request: SearchRequest) -> dict:
    original = request
    suggestion = suggest_name(request.name)
    if suggestion:
        # Search both spellings. A suggestion is not proof of identity.
        request = request.model_copy(update={"name": suggestion, "alias": request.name})
    translated = original.alias if suggestion else ""
    if not translated and re.search(r"[א-ת]", request.name) and not re.search(r"[a-zA-Z]", request.alias):
        if os.getenv("MIANI_CACHE_ENABLED", "1") == "0":
            translated = english_name(request.name, MODEL_URL, MODEL_NAME)
        else:
            translated, _ = NAME_SNAPSHOTS.load(
                cache_key([request.name, MODEL_URL, MODEL_NAME, bool(os.getenv("GROQ_API_KEY"))]),
                lambda: english_name(request.name, MODEL_URL, MODEL_NAME))
    if os.getenv("MIANI_CACHE_ENABLED", "1") == "0":
        sources, selected = retrieve_evidence(request, translated)
    else:
        key = cache_key([request.model_dump(), translated, SEARCH_BACKEND])
        (sources, selected), _ = EVIDENCE_SNAPSHOTS.load(
            key, lambda: retrieve_evidence(request, translated),
            acceptable=lambda pair: bool(pair[1]), stale_on_error=False)
    if not sources:
        return {"status": "empty", "sources": [], "claims": []}
    if suggestion and not any(name_quality(tokens(s.title + " " + s.snippet), tokens(suggestion)) >= STRONG_NAME
                              for s in sources):
        suggestion = None
        request = original
        sources, selected = retrieve_evidence(request, original.alias)
        if not sources:
            return {"status": "empty", "sources": [], "claims": []}
    hint_count = sum(bool(hint) for hint in (request.affiliation, request.field))
    try:
        claims = compose_answer(request, sources, selected) if selected else []
        # Retry an unusable draft once against identical evidence. Never relax
        # verification or retry a non-human classification as a human.
        if claims == [] and selected and any(source.person_signal > 0 and source.summary_eligible for source in sources):
            claims = compose_answer(request, sources, selected)
    except PersonNotEstablished:
        return {"status": "unconfirmed_person", "sources": [], "claims": [], "summary": ""}
    weak = any(not source.summary_eligible for source in sources)
    return {
        "status": "model_unavailable" if claims is None else "summarized" if claims else "weak_match" if weak else "no_summary",
        "name_only": hint_count == 0,
        "weak_match": weak,
        "search_limited": True,
        "sources": sources,
        "claims": claims or [],
        "summary": " ".join(claim.text for claim in claims or []),
        "source_count": len(sources),
        "domain_count": len({source.domain for source in sources}),
        "suggested_name": suggestion,
    }


def retrieve_evidence(request: SearchRequest, translated: str = ""):
    sources = rank_sources(request, search_web(request, translated), translated, limit=12)
    if not sources:
        return [], []
    pages = fetch_passages(sources)
    names = [n for n in (request.name, request.alias, translated) if n]
    # Rerank downloaded content before choosing the final five, so a promising
    # biography is not discarded solely because its search snippet is short.
    documents = []
    for source in sources:
        chunks = pages.get(source.id, [])
        text = " ".join(chunks)
        if generic_people_index(source.title, text or source.snippet, source.url):
            continue
        human = person_signal(source.title, text or source.snippet, names)
        if human < 0:
            continue
        matching = [chunk for chunk in chunks if any(name_quality(tokens(chunk), tokens(n)) >= STRONG_NAME for n in names)]
        hints_matched = [h for h in (request.affiliation, request.field) if h and any(
            contains_phrase(tokens(chunk), tokens(h)) for chunk in matching)]
        documents.append((source, matching, human, hints_matched))
    body_scores = bm25_scores([" ".join(chunks) for _, chunks, _, _ in documents],
                             " ".join((*names, request.affiliation, request.field)))
    rescored = [source.model_copy(update={
        "score": source.score + score + max(human, 0) + 2 * len(matched),
        "person_signal": human,
    }) for (source, _, human, matched), score in zip(documents, body_scores)]
    rescored.sort(key=lambda source: (-source.score, source.url))
    unique = []
    for source in rescored:
        content = " ".join(pages.get(source.id, [])) or source.snippet
        if any(near_duplicate(content, " ".join(pages.get(old.id, [])) or old.snippet) for old in unique):
            continue
        unique.append(source)
    sources = diversify(unique, 5)
    if not sources:
        return [], []
    pages = {source.id: pages.get(source.id, []) for source in sources}
    # Recheck identity/context in the actual passage, not a distant page title.
    names = [n for n in (request.name, request.alias, translated) if n]
    hints = [h for h in (request.affiliation, request.field) if h]
    profiles = {source.id for source in sources if source.person_signal > 0 and any(
        name_quality(tokens(source.title), tokens(name)) >= STRONG_NAME for name in names)}
    selected = rank_passages(pages, " ".join((*names, *hints)), names=names, hints=hints, profile_ids=profiles)
    eligible_ids = {sid for sid, _ in selected}
    sources = [s.model_copy(update={"summary_eligible": s.id in eligible_ids}) for s in sources]
    best = {}
    for source_id, text in selected:
        best.setdefault(source_id, text)
    sources = [s.model_copy(update={"snippet": clean_text(best.get(s.id, s.snippet), 1400)}) for s in sources]
    log.info("sent_to_model=%s passages=%s", len(eligible_ids), len(selected))
    return sources, selected
