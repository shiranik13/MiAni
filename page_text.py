"""Fetch public search-result pages and rank passages for the answer model."""
import asyncio
import logging
import math
import re
import unicodedata
from collections import Counter

import httpx
import trafilatura

log = logging.getLogger("miani.retrieval")


def words(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", text)


def passages(text):
    # Balance chunks so a short tail does not become a separate passage.
    parts = text.split()
    if not parts:
        return []
    size = math.ceil(len(parts) / math.ceil(len(parts) / 150))
    chunks = [parts[i:i + size] for i in range(0, len(parts), size)]
    return [" ".join(chunk) for chunk in chunks if chunk]


def fetch_passages(sources):
    async def fetch_all():
        async with httpx.AsyncClient(timeout=5, follow_redirects=True, trust_env=False) as client:
            async def fetch(source):
                try:
                    async with asyncio.timeout(5):
                        async with client.stream("GET", source.url) as response:
                            response.raise_for_status()
                            if "text/html" not in response.headers.get("content-type", ""):
                                return source.id, passages(source.snippet)
                            body = bytearray()
                            async for chunk in response.aiter_bytes():
                                body.extend(chunk)
                                if len(body) > 2_000_000:
                                    return source.id, passages(source.snippet)
                        text = await asyncio.to_thread(
                            trafilatura.extract, bytes(body), favor_precision=True, include_comments=False
                        )
                        return source.id, passages(text or source.snippet)
                except Exception as exc:
                    log.warning("Page extraction failed for source %s: %s", source.id, type(exc).__name__)
                    return source.id, passages(source.snippet)
            return dict(await asyncio.gather(*(fetch(source) for source in sources[:5])))
    return asyncio.run(fetch_all())


def rank_passages(pages, query, limit=8):
    items = [(source_id, text, Counter(words(text))) for source_id, chunks in pages.items() for text in chunks]
    if not items:
        return []
    terms = set(words(query))
    df = Counter(term for _, _, counts in items for term in terms.intersection(counts))
    average = sum(sum(counts.values()) for _, _, counts in items) / len(items) or 1

    def score(item):
        _, _, counts = item
        length = sum(counts.values())
        norm = 1.2 * (0.25 + 0.75 * length / average)
        return sum(math.log1p((len(items) - df[t] + 0.5) / (df[t] + 0.5))
                   * 2.2 * counts[t] / (counts[t] + norm) for t in terms if counts[t])

    ranked = sorted(items, key=score, reverse=True)
    # Reserve one passage for each source before filling the remaining slots.
    first, rest, seen = [], [], set()
    for source_id, text, _ in ranked:
        if source_id in seen:
            rest.append((source_id, text))
        else:
            seen.add(source_id)
            first.append((source_id, text))
    return (first + rest)[:limit]
