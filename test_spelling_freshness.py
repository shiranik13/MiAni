import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from app import SearchRequest, _search_web, source_from_hit
from freshness import near_duplicate, publication_date, recency_bonus
from name_correction import damerau, suggest_name


class SpellingFreshnessTests(unittest.TestCase):
    def test_hebrew_name_correction(self):
        self.assertEqual(suggest_name("בין ימין נתניהו"), "בנימין נתניהו")
        self.assertEqual(suggest_name("בנימן נתניהו"), "בנימין נתניהו")
        self.assertIsNone(suggest_name("בנימין נתניהו"))
        self.assertIsNone(suggest_name("עלי סלאם"))
        self.assertEqual(damerau("abcd", "abdc"), 1)

    def test_publication_dates_and_bounded_bonus(self):
        now = datetime.now(timezone.utc)
        recent = publication_date((now - timedelta(days=2)).isoformat())
        old = publication_date((now - timedelta(days=500)).isoformat())
        self.assertGreater(recency_bonus(recent, now), recency_bonus(old, now))
        self.assertIsNone(publication_date("unknown"))
        self.assertIsNone(publication_date((now + timedelta(days=3)).isoformat()))
        self.assertEqual(recency_bonus(None, now), 0)

    def test_news_hit_and_url(self):
        hit = {"url": "https://example.org/story", "title": "Dana Cohen news",
               "body": "Dana Cohen spoke at a conference.", "date": "2020-01-02T10:00:00Z"}
        source = source_from_hit(hit)
        self.assertEqual(source.domain, "example.org")
        self.assertIsNotNone(source.published_at)
        search = Mock()
        search.text.return_value = []
        search.news.return_value = [hit]
        with patch("app.DDGS") as ddgs:
            ddgs.return_value.__enter__.return_value = search
            results = _search_web(SearchRequest(name="Dana Cohen"))
        self.assertEqual(len(results), 1)
        self.assertTrue(search.news.called)

    def test_near_duplicates_do_not_match_short_or_different_text(self):
        text = " ".join(f"word{i}" for i in range(30))
        self.assertTrue(near_duplicate(text, text))
        self.assertFalse(near_duplicate("Dana Cohen", "Dana Cohen"))
        self.assertFalse(near_duplicate(text, " ".join(f"other{i}" for i in range(30))))


if __name__ == "__main__":
    unittest.main()
