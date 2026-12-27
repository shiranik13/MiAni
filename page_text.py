"""Fetch public search-result pages and rank passages for the answer model."""
import asyncio
import logging
import re
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx
import trafilatura
from retrieval import tokens as words, name_quality, contains_phrase, bm25_scores, STRONG_NAME
from person_profiles import person_signal
from freshness import publication_date

log = logging.getLogger("miani.retrieval")


def page_publication_date(body):
    """Read explicit publication metadata, never a modification timestamp."""
    class MetaDates(HTMLParser):
        def __init__(self):
            super().__init__()
            self.dates = []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
            if tag == "meta" and key in {"article:published_time", "datepublished", "pubdate", "publishdate"}:
                self.dates.append(attrs.get("content", ""))
    parser = MetaDates()
    text = bytes(body).decode("utf-8", errors="replace") if isinstance(body, (bytes, bytearray)) else body
    parser.feed(text)
    dates = parser.dates + re.findall(r'"datePublished"\s*:\s*"([^"]+)"', text)
    return next((date for value in dates if (date := publication_date(value))), None)


def news_passage_bonus(date, now=None):
    if not date:
        return 0.4
    try:
        days = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(date)).days
    except (ValueError, TypeError):
        return 0.4
    return 2.5 if 0 <= days <= 30 else 1.5 if 0 <= days <= 90 else 0.4 if 0 <= days <= 365 else 0


def passages(text):
    """Pack complete sentences; overlap to preserve names/context at boundaries.

    Lecture 1 slide 47 motivates text units; 150 words and overlap are app choices.
    Very long unpunctuated sentences use bounded overlapping word windows.
    """
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", "[…]", text, flags=re.I)
    text = re.sub(r"(?<!\w)(?:\+?\d[ .()-]*){9,15}(?!\w)", "[…]", text)
    sentences = re.split(r"(?<=[.!?。！？])\s+|\n\s*\n", text.strip())
    units = []
    for sentence in sentences:
        parts = sentence.split()
        if len(parts) <= 150:
            if parts:
                units.append(" ".join(parts))
        else:
            for start in range(0, len(parts), 130):
                units.append(" ".join(parts[start:start + 150]))
                if start + 150 >= len(parts):
                    break
    chunks, current = [], []
    for unit in units:
        if current and sum(len(s.split()) for s in current) + len(unit.split()) > 150:
            chunks.append(" ".join(current))
            previous = current[-1]
            current = [previous] if len(previous.split()) + len(unit.split()) <= 150 else []
        current.append(unit)
    if current:
        chunks.append(" ".join(current))
    return list(dict.fromkeys(chunks))


def fetch_passages(sources):
    async def fetch_all():
        async with httpx.AsyncClient(timeout=5, follow_redirects=True, trust_env=False) as client:
            async def fetch(source):
                try:
                    # The exact-title Hebrew API supplies an intro already.
                    # Preserve it if the article HTML is unavailable or noisy.
                    if ((urlsplit(source.url).hostname or "").endswith(".wikipedia.org")
                            and len(source.snippet) > 430 and source.person_signal > 0):
                        return source.id, passages(source.snippet)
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
                        published = page_publication_date(body)
                        if published:
                            source.published_at = published
                            source.date_verified = True
                        return source.id, passages(text or source.snippet)
                except Exception as exc:
                    log.warning("Page extraction failed for source %s: %s", source.id, type(exc).__name__)
                    return source.id, passages(source.snippet)
            return dict(await asyncio.gather(*(fetch(source) for source in sources[:10])))
    return asyncio.run(fetch_all())


def rank_passages(pages, query, limit=8, *, names=None, hints=(), profile_ids=(), news_dates=None):
    items = [(sid, text) for sid, chunks in pages.items() for text in chunks]
    scores = bm25_scores([text for _, text in items], query)
    name_tokens = [words(name) for name in names or ()]
    hint_tokens = [words(hint) for hint in hints]
    # Context may be stated in the person's introduction but omitted from a later
    # paragraph about their work. Only name-anchored passages establish context;
    # an unrelated paragraph elsewhere on the page cannot establish identity.
    anchored_context = {}
    for sid, text in items:
        text_words = words(text)
        if name_tokens and max(name_quality(text_words, name) for name in name_tokens) >= STRONG_NAME:
            anchored_context.setdefault(sid, set()).update(
                i for i, hint in enumerate(hint_tokens) if contains_phrase(text_words, hint))
    ranked, seen = [], set()
    for (sid, text), score in zip(items, scores):
        tokens = words(text)
        if name_tokens:
            named = max(name_quality(tokens, name) for name in name_tokens) >= STRONG_NAME
            surnames = {name[-1] for name in name_tokens if name}
            continuation = (sid in profile_ids and len(tokens) >= 8 and
                            (bool(surnames.intersection(tokens)) or bool({'he','she','הוא','היא'}.intersection(tokens))))
            if not named and not continuation:
                continue
            if len(anchored_context.get(sid, set())) != len(hint_tokens):
                continue
            if person_signal('', text, names or ()) < 0:
                continue
        elif not set(tokens).intersection(words(query)):
            continue
        key = tuple(tokens)
        if key in seen:
            continue
        seen.add(key)
        score += sum(contains_phrase(tokens, hint) for hint in hint_tokens)
        score += max(0, person_signal('', text, names or ()))
        if news_dates is not None and sid in news_dates:
            score += news_passage_bonus(news_dates[sid])
        if re.search(r"[א-ת]", query) and re.search(r"[א-ת]", text):
            score += 0.75
        ranked.append((sid, text, score))
    ranked.sort(key=lambda item: (-item[2], item[0], item[1]))
    chosen, counts = [], Counter()
    # Give each eligible source one passage before adding continuations. This
    # preserves complementary evidence when two long pages fill the budget.
    for sid, text, _ in ranked:
        if not counts[sid]:
            chosen.append((sid, text))
            counts[sid] += 1
        if len(chosen) >= limit:
            return chosen
    for sid, text, _ in ranked:
        if counts[sid] < 3 and (sid, text) not in chosen:
            chosen.append((sid, text))
            counts[sid] += 1
        if len(chosen) >= limit:
            break
    return chosen
