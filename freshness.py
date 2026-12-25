"""Publication-date and near-duplicate signals for retrieved public documents."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from retrieval import tokens


def publication_date(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        date = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            return None
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    date = date.astimezone(timezone.utc)
    if date > datetime.now(timezone.utc):
        return None
    return date.isoformat()


def recency_bonus(value, now=None):
    if not value:
        return 0.0
    try:
        date = datetime.fromisoformat(value)
        age = ((now or datetime.now(timezone.utc)) - date).days
    except (ValueError, TypeError):
        return 0.0
    if age < 0:
        return 0.0
    return 0.7 if age <= 30 else 0.4 if age <= 180 else 0.2 if age <= 365 else 0.0


def near_duplicate(first, second):
    def shingles(text):
        words = tokens(text)
        return {tuple(words[i:i + 3]) for i in range(len(words) - 2)} if len(words) >= 15 else set()
    a, b = shingles(first), shingles(second)
    return bool(a and b and len(a & b) / len(a | b) >= 0.82)
