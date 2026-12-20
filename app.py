import html
import logging
import math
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


FRONTEND = Path(__file__).resolve().parent / "frontend" / "dist"
MODEL_URL = os.getenv("MODEL_URL", "http://127.0.0.1:8011/v1").rstrip("/")
MODEL_NAME = os.getenv("MODEL_NAME", "qwen-local")
SEARCH_BACKEND = os.getenv("SEARCH_BACKEND", "auto")
EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", re.I)
PHONE = re.compile(r"(?<!\w)(?:\+?\d[ .()-]*){9,15}(?!\w)")
BM25_K1 = 1.2
BM25_B = 0.75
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


class Claim(BaseModel):
    text: str = Field(min_length=1, max_length=260)
    source_ids: list[int] = Field(min_length=1, max_length=3)


def tokens(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)


def contains_phrase(content: list[str], query: list[str]) -> bool:
    return bool(query) and any(
        content[i : i + len(query)] == query for i in range(len(content) - len(query) + 1)
    )


def canonical_url(url: str) -> str:
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid", "msclkid"}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", urlencode(query), ""))


def name_quality(words: list[str], name: list[str]) -> float:
    if not name:
        return 0
    if contains_phrase(words, name):
        return 1
    if contains_phrase(words, list(reversed(name))):
        return 0.9

    def matches(word, target):
        return word == target or (bool(re.search(r"[א-ת]", target))
                                  and any(word == prefix + target for prefix in "הובלמשכ"))

    best = 0.0
    for order in (name, list(reversed(name))):
        for start, word in enumerate(words):
            if not matches(word, order[0]):
                continue
            pos = start
            for target in order[1:]:
                pos = next((i for i in range(pos + 1, min(len(words), pos + 4))
                            if matches(words[i], target)), -1)
                if pos < 0:
                    break
            if pos >= 0:
                best = max(best, 0.8 if pos - start == len(order) - 1 else 0.45)
    return best


def diversify(sources: list[Source], limit: int = 5) -> list[Source]:
    first, rest, domains = [], [], set()
    for source in sources:
        if source.domain in domains:
            rest.append(source)
        else:
            domains.add(source.domain)
            first.append(source)
    return (first + rest)[:limit]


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

    def collect(search, queries):
        nonlocal raw_count, dedup_count, successes
        for index, query in enumerate(queries, 1):
            region = "il-he" if re.search(r"[א-ת]", query) else "us-en"
            hits = None
            for attempt in range(2):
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

    with DDGS(timeout=5) as search:
        collect(search, search_queries(request, translated))
        names = [tokens(n) for n in (request.name, request.alias, translated) if n]
        domains = {s.domain for s in found.values() if any(
            name_quality(words, name) >= 0.8 for words in (tokens(s.title), tokens(s.snippet)) for name in names)}
        if len(domains) < 3:
            extra = [f"{name} {suffix}" for name in dict.fromkeys(n for n in (request.name, request.alias, translated) if n)
                     for suffix in (("ראיון", "חדשות", "אתר רשמי") if re.search(r"[א-ת]", name)
                                    else ("interview", "news", "official site"))]
            collect(search, [q for q in extra if q not in search_queries(request, translated)])
    counts = Counter()
    results = []
    for source in found.values():
        if counts[source.domain] < 2:
            counts[source.domain] += 1
            results.append(source)
    log.info("retrieval after_ddgs=%s after_url_dedup=%s after_domain_cap=%s domains=%s",
             raw_count, dedup_count, len(results), len(counts))
    if not found and not raw_count:
        log.warning("DDGS returned no results across all queries")
    if not successes:
        raise HTTPException(502, "מנוע החיפוש אינו זמין כרגע. אפשר לנסות שוב בעוד רגע.")
    return results


def rank_sources(request: SearchRequest, sources: list[Source], translated: str = "") -> list[Source]:
    names = [tokens(name) for name in (request.name, request.alias, translated) if name]
    # Translated names are available on retrieved hits through their matching text.
    hints = [(hint, tokens(hint)) for hint in (request.affiliation, request.field) if hint]
    terms = {word for phrase in names for word in phrase}
    terms.update(word for _, phrase in hints for word in phrase)
    candidates = []
    df = Counter()
    for source in sources:
        title, snippet = tokens(source.title), tokens(source.snippet)
        quality = max((name_quality(words, name) for words in (title, snippet) for name in names), default=0)
        matched = [hint for hint, phrase in hints if contains_phrase(title, phrase) or contains_phrase(snippet, phrase)]
        freq = Counter(title + snippet)
        df.update(terms.intersection(freq))
        candidates.append((source.model_copy(update={"matched_hints": matched, "name_match": quality}), freq, len(title + snippet)))
    strong = sum(source.name_match >= 0.8 for source, _, _ in candidates)
    if strong >= 5:
        candidates = [item for item in candidates if item[0].name_match >= 0.8]
    log.info("after_name_filter=%s strong_names=%s", len(candidates), strong)
    if not candidates:
        return []
    count = len(sources)
    avg_length = sum(len(tokens(s.title)) + len(tokens(s.snippet)) for s in sources) / count or 1
    idf = {term: math.log(count / freq) for term, freq in df.items()}

    def score(item):
        source, freq, length = item
        norm = BM25_K1 * ((1 - BM25_B) + BM25_B * length / avg_length)
        bm25 = sum(weight * ((BM25_K1 + 1) * freq[term]) / (freq[term] + norm)
                   for term, weight in idf.items() if freq[term])
        penalty = 0 if source.name_match >= 0.8 else 3 if source.name_match else 8
        return bm25 + 3 * len(source.matched_hints) + source.name_match - penalty

    ranked = [source.model_copy(update={"score": score(item)}) for item in candidates for source in [item[0]]]
    ranked.sort(key=lambda s: -s.score)
    log.info("after_context_ranking=%s with_context=%s", len(ranked), sum(bool(s.matched_hints) for s in ranked))
    return [source.model_copy(update={"id": i}) for i, source in enumerate(diversify(ranked, 5), 1)]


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
    passages = rank_passages(pages, " ".join((request.name, request.alias, translated, request.affiliation, request.field)))
    best = {}
    for source_id, text in passages:
        best.setdefault(source_id, text)
    sources = [source.model_copy(update={"snippet": best.get(source.id, source.snippet)}) for source in sources]
    log.info("after_context_filter=%s sent_to_model=%s domains=%s passages=%s",
             len(sources), len({sid for sid, _ in passages}), len({s.domain for s in sources}), len(passages))
    claims = compose_answer(request, sources, passages) if passages else []
    weak = hint_count > 0 and not any(source.matched_hints for source in sources)
    return {
        "status": "model_unavailable" if claims is None else "summarized" if claims else "weak_match" if weak else "no_summary",
        "name_only": hint_count == 0,
        "sources": sources,
        "claims": claims or [],
        "source_count": len(sources),
        "domain_count": len({source.domain for source in sources}),
    }
