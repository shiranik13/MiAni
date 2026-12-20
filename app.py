import html
import logging
import os
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ddgs import DDGS
from ddgs.exceptions import DDGSException
from tldextract import TLDExtract
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from response_writer import english_name, write_answer
from page_text import fetch_passages, rank_passages
from retrieval import tokens, contains_phrase, name_quality, bm25_scores, STRONG_NAME


FRONTEND = Path(__file__).resolve().parent / "frontend" / "dist"
MODEL_URL = os.getenv("MODEL_URL", "http://127.0.0.1:8011/v1").rstrip("/")
MODEL_NAME = os.getenv("MODEL_NAME", "qwen-local")
SEARCH_BACKEND = os.getenv("SEARCH_BACKEND", "auto")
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


class Evidence(BaseModel):
    source_id: int
    passage_id: int
    quote: str


class Claim(BaseModel):
    text: str = Field(min_length=1, max_length=260)
    source_ids: list[int] = Field(min_length=1, max_length=3)
    evidence: list[Evidence] = Field(default_factory=list)


def canonical_url(url: str) -> str:
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid", "msclkid"}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", urlencode(query), ""))


def diversify(sources: list[Source], limit: int = 5) -> list[Source]:
    """Preserve relevance order; cap each website only after scoring."""
    counts = Counter()
    chosen = []
    for source in sources:
        if counts[source.domain] >= 2:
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
        parsed = urlsplit(hit.get("href", ""))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
            return None
    except (TypeError, ValueError):
        return None
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"} or "." not in parsed.hostname:
        return None
    domain = domain_parts(parsed.hostname).top_domain_under_public_suffix or parsed.hostname
    return Source(
        id=0,
        title=clean_text(hit.get("title", "") or parsed.hostname, 160),
        url=urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")),
        domain=domain,
        snippet=clean_text(hit.get("body", "") or "", 430),
    )


def search_queries(request: SearchRequest, translated: str = "") -> list[str]:
    names = list(dict.fromkeys(n for n in (request.name, request.alias, translated) if n))
    hints = [hint for hint in (request.affiliation, request.field) if hint]
    queries = []
    for name in names:
        if hints:
            queries.append(" ".join(f'"{value}"' for value in [name, *hints]))
        queries.extend([f'"{name}"', name, f'{name} {"ויקיפדיה" if re.search(r"[א-ת]", name) else "Wikipedia"}'])
    return list(dict.fromkeys(queries))


def search_web(request: SearchRequest, translated: str = "") -> list[Source]:
    found = {}
    raw_count = 0
    dedup_count = 0
    successes = 0
    started = time.monotonic()
    attempts = 0
    query_limit = 8
    time_budget = 20

    def collect(search, queries):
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
                    hits = list(search.text(query, max_results=15, region=region, backend=SEARCH_BACKEND))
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
            dedup_count = len(found)

    with DDGS(timeout=3) as search:
        collect(search, search_queries(request, translated))
        names = [tokens(n) for n in (request.name, request.alias, translated) if n]
        domains = {s.domain for s in found.values() if any(
            name_quality(words, name) >= 0.8 for words in (tokens(s.title), tokens(s.snippet)) for name in names)}
        if len(domains) < 3:
            extra = [f"{name} {suffix}" for name in dict.fromkeys(n for n in (request.name, request.alias, translated) if n)
                     for suffix in (("ראיון", "חדשות", "אתר רשמי") if re.search(r"[א-ת]", name)
                                    else ("interview", "news", "official site"))]
            collect(search, [q for q in extra if q not in search_queries(request, translated)])
    results = list(found.values())
    log.info("retrieval after_ddgs=%s after_url_dedup=%s elapsed=%.2f attempts=%s",
             raw_count, dedup_count, time.monotonic() - started, attempts)
    if not found and not raw_count:
        log.warning("DDGS returned no results across all queries")
    if not successes:
        raise HTTPException(502, "מנוע החיפוש אינו זמין כרגע. אפשר לנסות שוב בעוד רגע.")
    return results


def rank_sources(request: SearchRequest, sources: list[Source], translated: str = "") -> list[Source]:
    names = [tokens(n) for n in (request.name, request.alias, translated) if n]
    hints = [(hint, tokens(hint)) for hint in (request.affiliation, request.field) if hint]
    query = " ".join((request.name, request.alias, translated, request.affiliation, request.field))
    scores = bm25_scores([f"{s.title} {s.snippet}" for s in sources], query)
    ranked = []
    for source, bm25 in zip(sources, scores):
        title, snippet = tokens(source.title), tokens(source.snippet)
        quality = max((name_quality(words, name) for words in (title, snippet) for name in names), default=0)
        if not quality:
            continue
        matched = [hint for hint, phrase in hints if contains_phrase(title, phrase) or contains_phrase(snippet, phrase)]
        eligible = quality >= STRONG_NAME and len(matched) == len(hints)
        score = bm25 + 3 * len(matched) + quality
        ranked.append(source.model_copy(update={"score": score, "name_match": quality,
                                               "matched_hints": matched, "summary_eligible": eligible}))
    ranked.sort(key=lambda s: (not s.summary_eligible, -s.score))
    log.info("after_name_filter=%s eligible=%s", len(ranked), sum(s.summary_eligible for s in ranked))
    return [s.model_copy(update={"id": i}) for i, s in enumerate(diversify(ranked, 5), 1)]


def compose_answer(request: SearchRequest, sources: list[Source], passages: list[tuple[int, str]]) -> list[Claim] | None:
    by_source = {source.id: source for source in sources}
    evidence = [{"id": i, "title": by_source[source_id].title, "excerpt": text}
                for i, (source_id, text) in enumerate(passages, 1)]
    passage_sources = {i: source_id for i, (source_id, _) in enumerate(passages, 1)}
    context = " ".join((request.alias, request.affiliation, request.field)).strip()
    findings = write_answer(request.name, evidence, MODEL_URL, MODEL_NAME, context=context)
    if findings is None:
        return None
    return [
        Claim(
            text=clean_text(finding.sentence, 260),
            source_ids=list(dict.fromkeys(passage_sources[citation.source_id] for citation in finding.citations)),
            evidence=[Evidence(source_id=passage_sources[c.source_id], passage_id=c.source_id,
                               quote=clean_text(c.evidence, 430)) for c in finding.citations],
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
    return {"status": "ok"}


@app.post("/api/search")
def run_search(request: SearchRequest, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    translated = ""
    if re.search(r"[א-ת]", request.name) and not re.search(r"[a-zA-Z]", request.alias):
        translated = english_name(request.name, MODEL_URL, MODEL_NAME)
    sources = rank_sources(request, search_web(request, translated), translated)
    if not sources:
        return {"status": "empty", "sources": [], "claims": []}
    hint_count = sum(bool(hint) for hint in (request.affiliation, request.field))
    pages = fetch_passages(sources)
    # Recheck identity/context in the actual passage, not a distant page title.
    names = [n for n in (request.name, request.alias, translated) if n]
    hints = [h for h in (request.affiliation, request.field) if h]
    selected = rank_passages(pages, " ".join((*names, *hints)), names=names, hints=hints)
    eligible_ids = {sid for sid, _ in selected}
    sources = [s.model_copy(update={"summary_eligible": s.id in eligible_ids}) for s in sources]
    best = {}
    for source_id, text in selected:
        best.setdefault(source_id, text)
    sources = [s.model_copy(update={"snippet": clean_text(best.get(s.id, s.snippet), 1400)}) for s in sources]
    log.info("sent_to_model=%s passages=%s", len(eligible_ids), len(selected))
    claims = compose_answer(request, sources, selected) if selected else []
    weak = any(not source.summary_eligible for source in sources)
    return {
        "status": "model_unavailable" if claims is None else "summarized" if claims else "weak_match" if weak else "no_summary",
        "name_only": hint_count == 0,
        "weak_match": weak,
        "search_limited": True,
        "sources": sources,
        "claims": claims or [],
        "source_count": len(sources),
        "domain_count": len({source.domain for source in sources}),
    }
