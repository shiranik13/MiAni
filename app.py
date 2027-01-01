import html
import logging
import os
import re
import time
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit, unquote
import httpx

from ddgs import DDGS
from ddgs.exceptions import DDGSException
from tldextract import TLDExtract
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from response_writer import (english_name, write_answer, PersonNotEstablished, OFFICE,
                             CURRENT_OFFICE, office_supported)
from page_text import fetch_passages, rank_passages, news_passage_bonus, passages
from retrieval import tokens, contains_phrase, name_quality, bm25_scores, STRONG_NAME
from person_profiles import person_signal, authority_bonus, generic_people_index
from snapshots import SnapshotCache, cache_key
from name_correction import suggest_name
from freshness import publication_date, recency_bonus, near_duplicate
from structured_profile import structured_profile, OCCUPATIONS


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
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in os.getenv(
        "CORS_ORIGINS", "https://shiranik13.github.io"
    ).split(",") if origin.strip()],
    allow_methods=["POST"],
    allow_headers=["Content-Type"],
)
app.mount("/static", StaticFiles(directory=FRONTEND / "static", check_dir=False), name="static")


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=3, max_length=80)
    alias: str = Field(default="", max_length=80)
    affiliation: str = Field(default="", max_length=80)
    field: str = Field(default="", max_length=80)
    spelling_confirmed: bool = False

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
    is_news: bool = False
    date_verified: bool = False
    profile_text: str = Field(default="", exclude=True)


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


def biography_source(source: Source, names) -> bool:
    host = (urlsplit(source.url).hostname or "").lower()
    return (host.endswith(".wikipedia.org") and "/wiki/" in urlsplit(source.url).path
            and any(name_quality(tokens(source.title), name) >= STRONG_NAME for name in names)
            and source.person_signal > 0)


def source_person_signal(source, text, names):
    host = (urlsplit(source.url).hostname or "").lower()
    if host.endswith(".wikipedia.org") and any(
        name_quality(tokens(source.title), tokens(n)) >= STRONG_NAME for n in names if n
    ):
        # Wikipedia often inserts a nickname between first and last names
        # in its lead. Later sections may mention other people and entities.
        return person_signal(source.title, source.title + " " + text[:500], names)
    return person_signal(source.title, text, names)


def include_biography(chosen, candidates, names, limit):
    """Keep a verified profile alongside recent reporting when available."""
    if not chosen or any(biography_source(s, names) for s in chosen):
        return chosen
    profile = next((s for s in candidates if biography_source(s, names)), None)
    if not profile:
        return chosen
    return (chosen[:limit - 1] if len(chosen) >= limit else chosen) + [profile]


def include_recent_news(chosen, candidates, names, limit):
    """Reserve space for relevant recent reporting when the index has it."""
    result = list(chosen)
    eligible = [s for s in candidates if s.is_news and s.name_match >= STRONG_NAME
                and s.published_at and news_passage_bonus(s.published_at) >= 1.5
                and not opinion_source(s)]
    eligible.sort(key=lambda s: (s.date_verified, s.score), reverse=True)
    eligible_ids = {s.id for s in eligible}
    for source in eligible:
        if sum(s.id in eligible_ids for s in result) >= 2:
            break
        if any(s.id == source.id for s in result) or sum(s.domain == source.domain for s in result) >= 2:
            continue
        if len(result) < limit:
            result.append(source)
            continue
        replace = next((i for i in range(len(result) - 1, -1, -1)
                        if not biography_source(result[i], names)
                        and (not result[i].is_news or opinion_source(result[i]))), None)
        if replace is not None:
            result[replace] = source
    return result


def relative_headline(source, name):
    surname = re.escape(name.split()[-1])
    return bool(re.search(r"(?:בניו|בנותיו|בנו|בתו|אשתו|רעייתו|אחיו|אחותו|משפחתו|ילדיו)\s+של\s+(?:[א-ת]+\s+)?" + surname + r"\b",
                          source.title))


def opinion_source(source):
    return bool(re.search(r"(?:/opinion(?:s)?(?:/|$)|/דעות(?:/|$)|/דעה(?:/|$)|"
                          r"\bopinion\b|טור דעה|מאמר דעה|פרשנות|הגיעה העת|מסוכן מתמיד|"
                          r"מפחד\. ויש לו סיבות|כבר ניצח)", source.url + " " + source.title, re.I))


def clean_text(value: str, limit: int) -> str:
    value = html.unescape(re.sub(r"</?(?:b|strong|em|span|mark)\b[^>]*>", "", value, flags=re.I))
    value = PHONE.sub("[…]", EMAIL.sub("[…]", value))
    value = "".join(c for c in value if unicodedata.category(c) != "Cf")
    return " ".join(value.split())[:limit]


def source_from_hit(hit: dict, *, news=False) -> Source | None:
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
        is_news=news,
    )


def hebrew_profile(name: str) -> Source | None:
    """Look up an exact Hebrew article title as a biographical starting point."""
    if not re.search(r"[א-ת]", name):
        return None
    try:
        response = httpx.get("https://he.wikipedia.org/w/api.php", params={
            "action": "query", "titles": name, "redirects": 1,
            "prop": "extracts|info|pageprops", "exintro": 1, "explaintext": 1,
            "inprop": "url", "format": "json",
        }, headers={"User-Agent": "MiAniCourseProject/1.0"}, timeout=4)
        response.raise_for_status()
        for page in response.json().get("query", {}).get("pages", {}).values():
            if "missing" in page or "disambiguation" in page.get("pageprops", {}):
                continue
            title, text = page.get("title", ""), page.get("extract", "")
            if not text or name_quality(tokens(title), tokens(name)) < STRONG_NAME:
                continue
            source = source_from_hit({"href": page.get("fullurl", ""), "title": title, "body": text})
            if not source or source_person_signal(source, text[:1400], [name]) <= 0:
                continue
            if source:
                lead = clean_text(text, 3000)
                return source.model_copy(update={"snippet": lead[:1400], "profile_text": lead})
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        log.warning("Hebrew profile lookup failed: %s", type(exc).__name__)
    return None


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
                source = source_from_hit(hit, news=news)
                if source and source.snippet:
                    key = canonical_url(source.url)
                    if key not in found:
                        found[key] = source.model_copy(update={"url": key})
                    else:
                        old = found[key]
                        found[key] = old.model_copy(update={
                            "published_at": old.published_at or source.published_at,
                            "is_news": old.is_news or source.is_news})
            dedup_count = len(found)

    with DDGS(timeout=5) as search:
        queries = search_queries(request, translated)
        hebrew = bool(re.search(r"[א-ת]", request.name))
        # News must be queried with the name itself. Adding "חדשות" to
        # the news endpoint can bury actual articles under topic pages.
        collect(search, [request.name], news=True)
        if hebrew:
            surname = request.name.split()[-1]
            if len(surname) >= 4:
                collect(search, [surname], news=True)
        collect(search, queries[:2])
        names = [tokens(n) for n in (request.name, request.alias, translated) if n]
        def matching_domains():
            return {s.domain for s in found.values() if not generic_people_index(s.title, s.snippet, s.url) and any(
                name_quality(words, name) >= STRONG_NAME for words in (tokens(s.title), tokens(s.snippet)) for name in names)}
        # Reserve calls for an independent index before spending the entire
        # budget on variants at a provider that may be returning empty pages.
        if len(matching_domains()) < 3 and SEARCH_BACKEND != 'brave,mojeek,startpage':
            collect(search, queries[:2], backend='brave,mojeek,startpage')
        if not any(s.domain.endswith("wikipedia.org") for s in found.values()):
            collect(search, [f'"{request.name}"'], backend="wikipedia")
        collect(search, [f"{request.name} {'חדשות' if hebrew else 'news'}"])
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
    if re.search(r"[א-ת]", request.name):
        profile = hebrew_profile(request.name)
        if profile:
            key = canonical_url(profile.url)
            results = [s for s in results if canonical_url(s.url) != key]
            results.append(profile)
    log.info("retrieval after_ddgs=%s after_url_dedup=%s elapsed=%.2f attempts=%s",
             raw_count, dedup_count, time.monotonic() - started, attempts)
    if not found and not raw_count:
        log.warning("DDGS returned no results across all queries")
    if not successes and not results:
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
        if source.is_news and relative_headline(source, request.name):
            continue
        if generic_people_index(source.title, source.snippet, source.url):
            continue
        human = source_person_signal(source, source.snippet, [request.name, request.alias, translated])
        if human < 0:
            continue
        title, snippet = tokens(source.title), tokens(source.snippet)
        quality = max((name_quality(words, name) for words in (title, snippet) for name in names), default=0)
        if not quality:
            # A news headline often uses just the surname. Keep it for
            # page inspection only; it cannot establish identity itself.
            surname = tokens(request.name)[-1]
            if source.is_news and len(surname) >= 4 and surname in title + snippet:
                quality = 0.45
            else:
                continue
        matched = [hint for hint, phrase in hints if contains_phrase(title, phrase) or contains_phrase(snippet, phrase)]
        eligible = quality >= STRONG_NAME and len(matched) == len(hints)
        title_quality = max((name_quality(title, name) for name in names), default=0)
        hebrew_bonus = 2.0 if re.search(r"[א-ת]", request.name) and re.search(r"[א-ת]", source.title) else 0
        score = (bm25 + 3 * len(matched) + 2 * quality + title_quality + max(human, 0)
                 + authority_bonus(source.url) + hebrew_bonus
                 + (recency_bonus(source.published_at) * (3 if source.is_news else 1)
                    if quality >= STRONG_NAME or source.is_news else 0)
                 + (0.75 if source.is_news else 0)
                 - (6.0 if source.is_news and opinion_source(source) else 0)
                 + (0.8 * len(anchors.intersection(title + snippet)) / len(anchors) if anchors else 0))
        ranked.append(source.model_copy(update={"score": score, "name_match": quality,
                                               "matched_hints": matched, "summary_eligible": eligible, "person_signal": human}))
    ranked.sort(key=lambda s: (not s.summary_eligible, -s.score, canonical_url(s.url)))
    log.info("after_name_filter=%s eligible=%s", len(ranked), sum(s.summary_eligible for s in ranked))
    chosen = include_biography(diversify(ranked, limit, 3 if limit > 5 else 2), ranked, names, limit)
    return [s.model_copy(update={"id": i, "profile_text": s.profile_text or s.snippet
                                if biography_source(s, names) else s.profile_text})
            for i, s in enumerate(chosen, 1)]


def compose_answer(request: SearchRequest, sources: list[Source], passages: list[tuple[int, str]],
                   *, focus="balanced") -> list[Claim] | None:
    by_source = {source.id: source for source in sources}
    evidence = [{"id": i, "title": by_source[source_id].title, "excerpt": text,
                 "name_match": by_source[source_id].name_match,
                 "published_at": by_source[source_id].published_at,
                 "date_verified": by_source[source_id].date_verified,
                 "is_news": by_source[source_id].is_news,
                 "is_profile": (urlsplit(by_source[source_id].url).hostname or "").endswith(".wikipedia.org")}
                for i, (source_id, text) in enumerate(passages, 1)]
    passage_sources = {i: source_id for i, (source_id, _) in enumerate(passages, 1)}
    context = " ".join((request.alias, request.affiliation, request.field)).strip()
    options = {"focus": focus} if focus != "balanced" else {}
    findings = write_answer(request.name, evidence, MODEL_URL, MODEL_NAME, context=context, **options)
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


def profile_excerpts(request, sources, selected):
    """Extract an identity lead and documented background from the profile."""
    names = [tokens(n) for n in (request.name, request.alias) if n]
    for source in sources:
        if not biography_source(source, names):
            continue
        text = source.profile_text or next((text for sid, text in selected if sid == source.id), "")
        text = re.sub(r"\[\d+\]", "", text)
        sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
        result = []
        if re.search(r"[א-ת]", request.name):
            occupations = "|".join(re.escape(job) for job in sorted(OCCUPATIONS, key=len, reverse=True))
            for sentence in sentences[:3]:
                match = re.search(r"\b(?:הוא|היא)\s+(?:" + occupations + r")(?:\s+ישראל(?:י|ית))?\b", sentence)
                if not match or len(sentence) > 1500:
                    continue
                if tokens(request.name)[-1] not in tokens(sentence[:match.start()]):
                    continue
                result.append(Claim(text=f"{request.name} {match[0]}.", source_ids=[source.id],
                    evidence=[Evidence(source_id=source.id, passage_id=1, quote=sentence.strip())]))
                break
            if not result:
                continue
        for sentence in sentences:
            sentence = sentence.strip()
            if not 25 <= len(sentence) <= 300 or not sentence.endswith((".", "!", "?")):
                continue
            if sentence.endswith(("...", "…")):
                continue
            if not has_biographical_fact(sentence):
                continue
            if result and not re.search(r"\b(?:כיהן|כיהנה|שימש|שימשה|בעבר)\b", sentence):
                continue
            if OFFICE.search(sentence) and not office_supported(sentence, [], {}):
                continue
            if not re.search(r"[א-ת]", sentence) and re.search(r"[א-ת]", request.name):
                continue
            result.append(Claim(text="״" + sentence + "״", source_ids=[source.id],
                evidence=[Evidence(source_id=source.id, passage_id=1, quote=sentence)]))
            if len(result) == 3:
                break
        if result:
            return result
    return []


def profile_age(request, sources):
    """Calculate age only from an explicit full birth date in a matching profile."""
    months = {name: i for i, name in enumerate(
        "ינואר פברואר מרץ אפריל מאי יוני יולי אוגוסט ספטמבר אוקטובר נובמבר דצמבר".split(), 1)}
    names = [tokens(n) for n in (request.name, request.alias) if n]
    for source in sources:
        if not biography_source(source, names):
            continue
        lead = "".join(c for c in unicodedata.normalize("NFKD", source.snippet[:500])
                       if not unicodedata.combining(c))
        match = re.search(r"\b(?:נולד|נולדה)\s+ב[\s־-]*(\d{1,2})\s+ב(" + "|".join(months) +
                          r")\s+(\d{4})\b", lead)
        if not match:
            continue
        if match.start() > 180 or tokens(request.name)[-1] not in tokens(lead[:match.start()]):
            continue
        try:
            born = date(int(match[3]), months[match[2]], int(match[1]))
        except ValueError:
            continue
        today = date.today()
        age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        if 0 <= age <= 120:
            return {"value": age, "source_id": source.id}
    return None


def has_biographical_fact(text):
    return bool(re.search(
        r"\b(?:נולד|נולדה|כיהן|כיהנה|שימש|שימשה|למד|למדה|ייסד|ייסדה|"
        r"הוא פוליטיקאי|היא פוליטיקאית|הוא חוקר|היא חוקרת|הוא סופר|היא סופרת|"
        r"הוא פרופסור|היא פרופסורית|born|served as|is an? (?:politician|researcher|"
        r"professor|writer|scientist|lawyer|physician|artist))\b", text, re.I))


def structured_report(request, sources, profile):
    """Present structured statements as recorded, without inferring a current office."""
    source_id = max((s.id for s in sources), default=0) + 1
    jobs = ", ".join(profile["jobs"])
    roles = ", ".join(profile["roles"][:3])
    url = "https://www.wikidata.org/wiki/" + profile["id"]
    source = Source(id=source_id, title=profile["name"] + " – ויקינתונים", url=url,
                    domain="wikidata.org", snippet="עיסוקים מתועדים: " + jobs +
                    (". תפקידים מתועדים: " + roles if roles else ""), person_signal=1,
                    name_match=1, summary_eligible=True)
    job_list = profile["jobs"]
    female = {"פוליטיקאי": "פוליטיקאית", "מדינאי": "מדינאית", "איש צבא": "אשת צבא",
              "גנרל": "גנרלית", "קצין": "קצינה", "דיפלומט": "דיפלומטית", "חוקר": "חוקרת",
              "מדען": "מדענית", "סופר": "סופרת", "עיתונאי": "עיתונאית", "שחקן": "שחקנית",
              "זמר": "זמרת", "רופא": "רופאה", "עורך דין": "עורכת דין"}
    gender = profile.get("gender")
    if gender == "Q6581072":
        job_list = [female.get(j, j) for j in job_list]
    if gender in {"Q6581097", "Q6581072"}:
        connector = "הוא" if gender == "Q6581097" else "היא"
        description = ", ".join(job_list[:-1]) + (" ו" if len(job_list) > 1 else "") + job_list[-1]
        identity = f"{request.name} {connector} {description}."
    else:
        identity = f"העיסוקים המתועדים של {request.name} כוללים {jobs}."
    claims = [Claim(text=identity, source_ids=[source_id],
                    evidence=[Evidence(source_id=source_id, passage_id=1, quote="P106: " + jobs)])]
    if roles:
        claims.append(Claim(text=f"בין התפקידים המתועדים בוויקינתונים מופיעים {roles}.",
                            source_ids=[source_id], evidence=[Evidence(
                                source_id=source_id, passage_id=2, quote="P39: " + roles)]))
    age = None
    if profile["born"]:
        born, today = profile["born"], date.today()
        years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        if 0 <= years <= 120:
            age = {"value": years, "source_id": source_id}
    sources = [source, *sources[:4]]
    news_ids = [s.id for s in sources if s.is_news and s.published_at and not opinion_source(s)
                and news_passage_bonus(s.published_at) >= 1.5][:3]
    return {"status": "summarized", "summary_mode": "structured", "age": age, "sources": sources,
            "claims": claims, "summary": " ".join(c.text for c in claims),
            "source_count": len(sources), "domain_count": len({s.domain for s in sources}),
            "name_only": not (request.affiliation or request.field), "search_limited": True,
            "weak_match": False, "news_source_ids": news_ids}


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
    suggestion = None if request.spelling_confirmed else suggest_name(request.name)
    if suggestion:
        return {"status": "name_suggestion", "suggested_name": suggestion}
    key = cache_key([request.model_dump(), MODEL_URL, MODEL_NAME, SEARCH_BACKEND,
                     bool(os.getenv("GROQ_API_KEY")), "biography-intro-v5"])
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
    suggestion = None
    translated = ""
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
    has_profile = any(biography_source(s, [tokens(request.name)]) for s in sources)
    if not has_profile:
        structured = structured_profile(request.name)
        if structured:
            # A name alone cannot disambiguate a different person from the
            # institution or field supplied by the user.
            if not (request.affiliation or request.field):
                return structured_report(request, sources, structured)
    if not sources:
        return {"status": "empty", "sources": [], "claims": []}
    hint_count = sum(bool(hint) for hint in (request.affiliation, request.field))
    try:
        profile_ids = {s.id for s in sources if biography_source(s, [tokens(request.name), tokens(translated)])}
        profile_passages = [(sid, text) for sid, text in selected if sid in profile_ids]
        current_role_evidence = [(sid, text) for sid, text in selected if OFFICE.search(text)
                                 and CURRENT_OFFICE.search(text) and any(
            s.id == sid and s.date_verified and s.published_at and not opinion_source(s)
            and news_passage_bonus(s.published_at) >= 1.5 for s in sources)]
        # Prefer biographical evidence for the introduction. News stays in its
        # own list and should never turn a single remark into the person's bio.
        background = [(sid, text) for sid, text in selected
                      if any(s.id == sid and not s.is_news and s.person_signal > 0 for s in sources)]
        news_background = [(sid, text) for sid, text in selected if has_biographical_fact(text)]
        biography = (profile_passages + [(sid, text) for sid, text in current_role_evidence
                     if sid not in profile_ids]) if profile_passages else (background or news_background or selected)
        claims = compose_answer(request, sources, biography, focus="profile") if biography else []
        if not (profile_passages or background or news_background):
            claims = []
        if claims == [] and (profile_passages or background or news_background) and any(
            source.person_signal > 0 and source.summary_eligible for source in sources
        ):
            claims = compose_answer(request, sources, biography, focus="profile")
        if claims:
            claims = claims[:3]
    except PersonNotEstablished:
        if not has_profile or request.affiliation or request.field:
            return {"status": "unconfirmed_person", "sources": [], "claims": [], "summary": ""}
        claims = []
    summary_mode = "generated"
    if not claims and has_profile and not (request.affiliation or request.field):
        structured = structured_profile(request.name)
        if structured:
            return structured_report(request, sources, structured)
    if not claims:
        excerpts = profile_excerpts(request, sources, selected)
        if excerpts:
            claims = excerpts
            summary_mode = "extractive"
    news_sources = [s for s in sources if s.is_news and s.published_at and not opinion_source(s)
                    and news_passage_bonus(s.published_at) >= 1.5
                    and (not re.search(r"[א-ת]", request.name) or re.search(r"[א-ת]", s.title))]
    news_sources.sort(key=lambda s: (s.date_verified, s.published_at), reverse=True)
    news_ids, news_domains = [], set()
    for source in news_sources:
        if source.domain not in news_domains:
            news_ids.append(source.id)
            news_domains.add(source.domain)
        if len(news_ids) == 3:
            break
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
        "summary_mode": summary_mode,
        "age": profile_age(request, sources),
        "news_source_ids": news_ids,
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
        human = source_person_signal(source, text or source.snippet, names)
        if human < 0:
            continue
        matching = [chunk for chunk in chunks if any(name_quality(tokens(chunk), tokens(n)) >= STRONG_NAME for n in names)]
        if source.is_news and source.name_match < STRONG_NAME and not matching:
            continue
        hints_matched = [h for h in (request.affiliation, request.field) if h and any(
            contains_phrase(tokens(chunk), tokens(h)) for chunk in matching)]
        documents.append((source, matching, human, hints_matched))
    body_scores = bm25_scores([" ".join(chunks) for _, chunks, _, _ in documents],
                             " ".join((*names, request.affiliation, request.field)))
    rescored = [source.model_copy(update={
        "score": (source.score + score + max(human, 0) + 2 * len(matched)
                  + (news_passage_bonus(source.published_at) if source.is_news else 0)
                  - (6.0 if source.is_news and opinion_source(source) else 0)
                  + (0.75 if re.search(r"[א-ת]", request.name) and
                     re.search(r"[א-ת]", " ".join(chunks)) else 0)),
        "person_signal": human,
        "name_match": max(source.name_match, STRONG_NAME) if matching else source.name_match,
    }) for (source, matching, human, matched), score in zip(documents, body_scores)]
    rescored.sort(key=lambda source: (-source.score, source.url))
    recent_news = sum(s.is_news and bool(s.published_at) and news_passage_bonus(s.published_at) >= 1.5
                      for s in rescored)
    if recent_news >= 2:
        # Old articles surfaced by the news endpoint are background at best.
        rescored = [s for s in rescored if not (s.is_news and s.published_at
                    and news_passage_bonus(s.published_at) == 0)]
    unique = []
    for source in rescored:
        content = " ".join(pages.get(source.id, [])) or source.snippet
        if any(near_duplicate(content, " ".join(pages.get(old.id, [])) or old.snippet) for old in unique):
            continue
        unique.append(source)
    if re.search(r"[א-ת]", request.name):
        hebrew_sources = [s for s in unique if re.search(r"[א-ת]", s.title)]
        if len(hebrew_sources) >= 3:
            unique = hebrew_sources
    name_tokens = [tokens(n) for n in names]
    sources = include_biography(diversify(unique, 5), unique, name_tokens, 5)
    sources = include_recent_news(sources, unique, name_tokens, 5)
    if not sources:
        return [], []
    pages = {source.id: pages.get(source.id, []) for source in sources}
    # Recheck identity/context in the actual passage, not a distant page title.
    names = [n for n in (request.name, request.alias, translated) if n]
    hints = [h for h in (request.affiliation, request.field) if h]
    profiles = {source.id for source in sources if not source.is_news and source.person_signal > 0 and any(
        name_quality(tokens(source.title), tokens(name)) >= STRONG_NAME for name in names)}
    selected = rank_passages(pages, " ".join((*names, *hints)), names=names, hints=hints, profile_ids=profiles,
                             news_dates={s.id: s.published_at for s in sources if s.is_news})
    for source in reversed(sources):
        if source.id in profiles and source.profile_text:
            lead = passages(source.profile_text)[:2]
            if lead:
                selected = ([(source.id, text) for text in lead] +
                            [(sid, text) for sid, text in selected if sid != source.id])[:8]
    eligible_ids = {sid for sid, _ in selected}
    sources = [s.model_copy(update={"summary_eligible": s.id in eligible_ids}) for s in sources]
    best = {}
    for source_id, text in selected:
        best.setdefault(source_id, text)
    sources = [s.model_copy(update={"snippet": clean_text(best.get(s.id, s.snippet), 1400)}) for s in sources]
    log.info("sent_to_model=%s passages=%s", len(eligible_ids), len(selected))
    return sources, selected
