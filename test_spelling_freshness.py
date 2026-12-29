import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from app import (SearchRequest, Source, Claim, _search_web, source_from_hit, rank_sources,
                 app, hebrew_profile, source_person_signal, build_report, profile_excerpts, profile_age,
                 structured_report)
from freshness import near_duplicate, publication_date, recency_bonus
from name_correction import damerau, suggest_name
from page_text import page_publication_date, news_passage_bonus, rank_passages
from fastapi.testclient import TestClient
from response_writer import office_supported, DraftCitation


class SpellingFreshnessTests(unittest.TestCase):
    def test_structured_profile_is_labeled_and_does_not_assume_current_role(self):
        from datetime import date
        profile = {"id": "Q123", "name": "יאיר גולן", "jobs": ["פוליטיקאי", "קצין"], "roles": ["חבר הכנסת"],
                   "born": date(1962, 5, 14), "gender": "Q6581097"}
        report = structured_report(SearchRequest(name="יאיר גולן"), [], profile)
        self.assertEqual(report["summary_mode"], "structured")
        self.assertEqual(report["age"]["source_id"], report["sources"][0].id)
        self.assertIn("פוליטיקאי", report["claims"][0].text)
        self.assertIn("המתועדים", report["claims"][1].text)

    def test_profile_fallback_is_verbatim_and_labeled(self):
        profile = Source(id=1, title="דנה כהן", domain="wikipedia.org",
                         url="https://he.wikipedia.org/wiki/example", snippet="דנה כהן היא חוקרת באוניברסיטה.",
                         person_signal=1)
        result = profile_excerpts(SearchRequest(name="דנה כהן"), [profile], [(1, profile.snippet)])
        self.assertEqual(result[0].evidence[0].quote, profile.snippet)
        self.assertIn("דנה כהן היא חוקרת", result[0].text)

    def test_profile_fallback_uses_identity_before_unverified_office(self):
        profile = Source(id=1, title="יאיר גולן", domain="wikipedia.org",
                         url="https://he.wikipedia.org/wiki/test", person_signal=1,
                         snippet="יאיר גולן הוא פוליטיקאי ישראלי המשמש כשר לביטחון הפנים.")
        claims = profile_excerpts(SearchRequest(name="יאיר גולן"), [profile], [(1, profile.snippet)])
        self.assertEqual(claims[0].text, "יאיר גולן הוא פוליטיקאי ישראלי.")

    def test_wikipedia_lead_with_nickname(self):
        source = Source(id=1, title="בנימין נתניהו", domain="wikipedia.org",
                        url="https://he.wikipedia.org/wiki/test", snippet="בנימין (ביבי) נתניהו הוא פוליטיקאי ישראלי.")
        self.assertGreater(source_person_signal(source, source.snippet, ["בנימין נתניהו"]), 0)

    def test_biography_precedes_news_in_introduction(self):
        news = Source(id=2, title="Dana Cohen spoke", domain="example.org", url="https://example.org/2",
                      snippet="Dana Cohen spoke at a conference.", is_news=True, date_verified=True,
                      published_at=datetime.now(timezone.utc).isoformat())
        profile = Source(id=1, title="Dana Cohen", domain="wikipedia.org",
                         url="https://en.wikipedia.org/wiki/Dana_Cohen", snippet="Dana Cohen is a researcher.",
                         person_signal=1)
        bio = Claim(text="Dana Cohen is a researcher.", source_ids=[1])
        with (patch("app.retrieve_evidence", return_value=([news, profile], [(2, news.snippet), (1, profile.snippet)])),
              patch("app.compose_answer", return_value=[bio]) as compose):
            report = build_report(SearchRequest(name="Dana Cohen"))
        self.assertEqual([c.text for c in report["claims"]], [bio.text])
        self.assertEqual(compose.call_args.args[2], [(1, profile.snippet)])
        self.assertEqual(compose.call_args.kwargs["focus"], "profile")

    def test_age_requires_explicit_birth_date_in_profile(self):
        profile = Source(id=1, title="דנה כהן", domain="wikipedia.org",
                         url="https://he.wikipedia.org/wiki/test",
                         snippet="דנה כהן (נולדה ב-21 באוקטובר 1970) היא חוקרת.", person_signal=1)
        age = profile_age(SearchRequest(name="דנה כהן"), [profile])
        today = datetime.now().date()
        self.assertEqual(age["value"], today.year - 1970 - ((today.month, today.day) < (10, 21)))
        self.assertIsNone(profile_age(SearchRequest(name="דנה כהן"), [profile.model_copy(
            update={"snippet": "דנה כהן היא חוקרת."})]))

    def test_old_news_cannot_establish_current_office(self):
        citation = DraftCitation(source_id=1, evidence="אביגדור ליברמן, שר הביטחון וממלא מקום ראש הממשלה")
        self.assertFalse(office_supported("אביגדור ליברמן הוא שר הביטחון.", [citation],
                         {1: {"is_news": True, "date_verified": False}}))
        self.assertTrue(office_supported("אביגדור ליברמן כיהן כשר הביטחון.", [citation], {1: {}}))

    def test_profile_alone_cannot_establish_current_office(self):
        citation = DraftCitation(source_id=1, evidence="יאיר גולן משמש כשר לביטחון הפנים וסגן ראש הממשלה")
        sentence = "יאיר גולן משמש כשר לביטחון הפנים וסגן ראש הממשלה."
        self.assertFalse(office_supported(sentence, [citation], {1: {"is_profile": True}}))
        from datetime import datetime, timezone
        dated = {"date_verified": True, "published_at": datetime.now(timezone.utc).isoformat()}
        self.assertTrue(office_supported(sentence, [citation], {1: dated}))
        different = DraftCitation(source_id=1, evidence="יאיר גולן משמש כראש מפלגת הדמוקרטים")
        self.assertFalse(office_supported(sentence, [different], {1: dated}))

    def test_hebrew_profile_rejects_disambiguation(self):
        response = Mock()
        response.json.return_value = {"query": {"pages": {"1": {
            "title": "דנה כהן", "pageprops": {"disambiguation": ""},
            "extract": "דנה כהן היא חוקרת.", "fullurl": "https://he.wikipedia.org/wiki/example"}}}}
        with patch("app.httpx.get", return_value=response):
            self.assertIsNone(hebrew_profile("דנה כהן"))

    def test_suggestion_requires_confirmation(self):
        with TestClient(app) as client, patch("app.build_report", return_value={"status": "empty"}) as build:
            response = client.post("/api/search", json={"name": "בין ימין נתניהו"}).json()
            self.assertEqual(response["status"], "name_suggestion")
            self.assertEqual(response["suggested_name"], "בנימין נתניהו")
            build.assert_not_called()
            with patch.dict("os.environ", {"MIANI_CACHE_ENABLED": "0"}):
                client.post("/api/search", json={"name": "בין ימין נתניהו", "spelling_confirmed": True})
            build.assert_called_once()

    def test_explicit_publication_metadata_and_passage_order(self):
        self.assertEqual(page_publication_date('<meta property="article:published_time" content="2020-01-02T12:00:00Z">'),
                         "2020-01-02T12:00:00+00:00")
        self.assertIsNone(page_publication_date('<meta property="article:modified_time" content="2020-01-02">'))
        now = datetime.now(timezone.utc)
        recent = (now - timedelta(days=1)).isoformat()
        self.assertGreater(news_passage_bonus(recent, now), news_passage_bonus("2020-01-01T00:00:00+00:00", now))
        pages = {1: ["Dana Cohen spoke at a conference."], 2: ["Dana Cohen spoke at a conference yesterday."]}
        ranked = rank_passages(pages, "Dana Cohen", names=["Dana Cohen"], news_dates={2: recent})
        self.assertEqual(ranked[0][0], 2)

    def test_relative_news_headline_is_not_a_person_result(self):
        s = Source(id=0, title="בניו של ליברמן נחקרו", url="https://example.org/a",
                   domain="example.org", snippet="בניו של אביגדור ליברמן", is_news=True)
        self.assertEqual(rank_sources(SearchRequest(name="אביגדור ליברמן"), [s]), [])

    def test_hebrew_name_correction(self):
        self.assertEqual(suggest_name("בין ימין נתניהו"), "בנימין נתניהו")
        self.assertEqual(suggest_name("בנימן נתניהו"), "בנימין נתניהו")
        self.assertIsNone(suggest_name("בנימין נתניהו"))
        self.assertIsNone(suggest_name("עלי סלאם"))
        self.assertIsNone(suggest_name("יאיר גולן"))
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
