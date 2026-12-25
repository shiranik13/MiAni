import html
import logging
import math
import os
import re
import time
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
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
    published_at: str | None = None
    kind: str = "web"


class Claim(BaseModel):
    text: str = Field(min_length=1, max_length=260)
    source_ids: list[int] = Field(min_length=1, max_length=3)
    conflict: bool = False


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


CONTEXT_STOPWORDS = set("""
של את על עם הוא היא היה היתה גם או כי לא בו בו נולד נולדה בשם המכונה וכן בין עד מן
הוא היה משנת שנים ישראל ישראלי ישראלית ויקיפדיה הערך מידע אדם ראש העיר
the and for from with was were has his her born also who is an of in to a at by
wikipedia article person name israel israeli
""".split())


def automatic_context(request: SearchRequest, sources: list[Source], translated: str = "") -> list[str]:
    if request.affiliation or request.field or not sources:
        return []
    names = [tokens(n) for n in (request.name, request.alias, translated) if n]
    eligible = [s for s in sources if max(
        (name_quality(words, name) for words in (tokens(s.title), tokens(s.snippet)) for name in names),
        default=0) >= 0.8]
    if not eligible:
        return []
    # Prefer a directly matching Wikipedia article over a list or disambiguation page.
    def priority(source):
        title = source.title.casefold()
        ambiguous = any(marker in title for marker in ("disambiguation", "פירושונים", "may refer to"))
        wiki = source.domain == "wikipedia.org" and not ambiguous
        return (wiki, max((name_quality(tokens(source.title), n) for n in names), default=0))

    seed = max(eligible, key=priority)
    excluded = CONTEXT_STOPWORDS | {word for name in names for word in name}
    words = tokens(seed.title + " " + seed.snippet)
    counts = Counter(word for word in words if len(word) >= 3 and word.isalpha() and word not in excluded)
    first = {word: words.index(word) for word in counts}
    return sorted(counts, key=lambda word: (-counts[word], first[word]))[:8]


def clean_text(value: str, limit: int) -> str:
    value = html.unescape(re.sub(r"</?(?:b|strong|em|span|mark)\b[^>]*>", "", value, flags=re.I))
    value = PHONE.sub("[…]", EMAIL.sub("[…]", value))
    value = "".join(c for c in value if unicodedata.category(c) != "Cf")
    return " ".join(value.split())[:limit]


def clean_title(value: str) -> str:
    # Some search hits concatenate adjacent result titles without a separator.
    value = re.split(r"(?<=Wikipedia)(?=[A-Zא-ת])|(?<=ויקיפדיה)(?=[א-ת])|\.{3,}(?=\s*[A-Zא-ת])",
                     clean_text(value, 500), maxsplit=1, flags=re.I)[0]
    return value.strip(" |–-")[:160]


def publication_date(value) -> str | None:
    if not value:
        return None
    try:
        date = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        try:
            date = parsedate_to_datetime(str(value))
        except (TypeError, ValueError, OverflowError):
            return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    date = date.astimezone(timezone.utc)
    return date.isoformat() if date <= datetime.now(timezone.utc) else None


def freshness_bonus(value: str | None) -> float:
    date = publication_date(value)
    if not date:
        return 0
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(date)).days
    return 1.0 if age <= 30 else 0.6 if age <= 180 else 0.3 if age <= 365 else 0


def hebrew_share(text: str) -> float:
    letters = [char for char in text if char.isalpha()]
    return sum("א" <= char <= "ת" for char in letters) / len(letters) if letters else 0


def source_from_hit(hit: dict) -> Source | None:
    try:
        parsed = urlsplit(hit.get("href") or hit.get("url") or "")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
            return None
    except (TypeError, ValueError):
        return None
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"} or "." not in parsed.hostname:
        return None
    domain = domain_parts(parsed.hostname).top_domain_under_public_suffix or parsed.hostname
    return Source(
        id=0,
        title=clean_title(hit.get("title", "") or parsed.hostname),
        url=urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")),
        domain=domain,
        snippet=clean_text(hit.get("body", "") or "", 430),
        published_at=publication_date(hit.get("date")),
        kind="news" if hit.get("_kind") == "news" else "web",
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

    def collect(search, queries, kind="web"):
        nonlocal raw_count, dedup_count, successes
        for index, query in enumerate(queries, 1):
            region = "il-he" if re.search(r"[א-ת]", query) else "us-en"
            hits = None
            for attempt in range(2):
                try:
                    method = search.news if kind == "news" else search.text
                    hits = list(method(query, max_results=15, region=region,
                                       backend="auto" if kind == "news" else SEARCH_BACKEND))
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
                source = source_from_hit({**hit, "_kind": kind})
                if source and source.snippet:
                    key = canonical_url(source.url)
                    if key not in found:
                        found[key] = source.model_copy(update={"url": key})
                    else:
                        previous = found[key]
                        # Keep one title per URL and enrich it with the news date when available.
                        found[key] = previous.model_copy(update={
                            "published_at": previous.published_at or source.published_at,
                            "kind": "news" if kind == "news" else previous.kind,
                        })
            dedup_count = len(found)

    with DDGS(timeout=5) as search:
        collect(search, search_queries(request, translated))
        names = [tokens(n) for n in (request.name, request.alias, translated) if n]
        news_queries = [
            f"{name} {suffix}"
            for name in dict.fromkeys(n for n in (request.name, request.alias, translated) if n)
            for suffix in (("חדשות", "כתב אישום") if re.search(r"[א-ת]", name) else ("news", "indictment"))
        ]
        collect(search, news_queries, "news")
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


def rank_sources(request: SearchRequest, sources: list[Source], translated: str = "",
                 automatic: list[str] | None = None) -> list[Source]:
    names = [tokens(name) for name in (request.name, request.alias, translated) if name]
    automatic = automatic_context(request, sources, translated) if automatic is None else automatic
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
        words = set(tokens(source.title + " " + source.snippet))
        context_hits = len(words.intersection(automatic))
        inferred = min(2.25, 0.45 * context_hits) if automatic else 0
        if automatic and not context_hits:
            inferred -= 0.75
        hebrew = max(hebrew_share(source.title), hebrew_share(source.snippet))
        language_bonus = 0.6 if re.search(r"[א-ת]", request.name) and hebrew >= 0.6 else 0
        # Date is a modest tie-breaker for relevant results, never proof of identity.
        has_context = not (automatic or hints) or context_hits > 0 or bool(source.matched_hints)
        recent = freshness_bonus(source.published_at) if source.name_match >= 0.8 and has_context else 0
        return bm25 + 3 * len(source.matched_hints) + source.name_match - penalty + inferred + language_bonus + recent

    ranked = [source.model_copy(update={"score": score(item)}) for item in candidates for source in [item[0]]]
    ranked.sort(key=lambda s: -s.score)
    log.info("after_context_ranking=%s with_context=%s", len(ranked), sum(bool(s.matched_hints) for s in ranked))
    return [source.model_copy(update={"id": i}) for i, source in enumerate(diversify(ranked, 5), 1)]


def compose_answer(request: SearchRequest, sources: list[Source], passages: list[tuple[int, str]]) -> list[Claim] | None:
    by_source = {source.id: source for source in sources}
    evidence = [{"id": i, "document_id": source_id, "title": by_source[source_id].title, "excerpt": text}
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
            conflict=getattr(finding, "conflict", False),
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
    candidates = search_web(request, translated)
    automatic = automatic_context(request, candidates, translated)
    log.info("automatic_context_terms=%s", len(automatic))
    sources = rank_sources(request, candidates, translated, automatic)
    if not sources:
        return {"status": "empty", "sources": [], "claims": []}
    hint_count = sum(bool(hint) for hint in (request.affiliation, request.field))
    pages = fetch_passages(sources)
    passages = rank_passages(pages, " ".join((request.name, request.alias, translated, request.affiliation,
                                             request.field, *automatic)))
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
