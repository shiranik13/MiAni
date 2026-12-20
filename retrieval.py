"""Course IR primitives shared by document and passage ranking.

Course: lecture 1, slides 54/63/64; lecture 4, slides 24/25.
Application thresholds and bonuses are engineering choices, not probabilities.
"""
import math
import re
import unicodedata
from collections import Counter

BM25_K1 = 1.2
BM25_B = 0.75
STRONG_NAME = 0.8


def tokens(value):
    normalized = unicodedata.normalize("NFKD", value.casefold())
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)


def contains_phrase(content, query):
    return bool(query) and any(content[i:i + len(query)] == query
                               for i in range(len(content) - len(query) + 1))


def name_quality(words, name):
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


def bm25_scores(documents, query):
    """Exact lecture-4 IDF log(N/df), including zero IDF for common terms."""
    counts = [Counter(tokens(text)) for text in documents]
    if not counts:
        return []
    terms = set(tokens(query))
    df = Counter(t for row in counts for t in terms.intersection(row))
    average = sum(sum(row.values()) for row in counts) / len(counts) or 1
    scores = []
    for row in counts:
        norm = BM25_K1 * (1 - BM25_B + BM25_B * sum(row.values()) / average)
        scores.append(sum(math.log(len(counts) / df[t]) * (BM25_K1 + 1) * row[t]
                          / (row[t] + norm) for t in terms if row[t]))
    return scores
