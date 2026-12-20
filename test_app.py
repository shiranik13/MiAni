import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import Claim, SearchRequest, Source, app, rank_sources


def sample(title: str, slug: str, snippet: str) -> Source:
    return Source(id=0, title=title, url=f"https://example.org/{slug}", domain="example.org", snippet=snippet)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.same_name = sample("Dana Cohen", "architect", "Dana Cohen is an architect.")
        self.match = sample("Dana Cohen", "university", "Dana Cohen teaches at Northern University.")
        self.unrelated = sample("David Cohen and Dana Levi", "event", "Participants in a seminar.")

    def test_ranking_requires_name_and_prioritizes_context(self):
        request = SearchRequest(name="Dana Cohen", affiliation="Northern University")
        ranked = rank_sources(request, [self.same_name, self.unrelated, self.match])
        self.assertEqual([source.url for source in ranked], [self.match.url, self.same_name.url])
        self.assertEqual(ranked[0].matched_hints, ["Northern University"])

    def test_terms_in_every_candidate_have_zero_idf_and_preserve_search_order(self):
        request = SearchRequest(name="דנה כהן", field="היסטוריה")
        first = sample("דנה כהן", "first", "דנה כהן מרצה באוניברסיטה")
        repeated = sample("דנה כהן", "second", "דנה כהן דנה כהן")
        ranked = rank_sources(request, [first, repeated])
        self.assertEqual([source.url for source in ranked], [first.url, repeated.url])

    def test_weak_match_does_not_generate(self):
        with patch("app.search_web", return_value=[self.same_name]), patch("app.generate_summary") as generate:
            result = self.client.post("/api/search", json={"name": "Dana Cohen", "affiliation": "Northern University"})
        self.assertEqual(result.json()["status"], "weak_match")
        generate.assert_not_called()

    def test_generated_summary_only_receives_sources_with_the_requested_context(self):
        with (
            patch("app.search_web", return_value=[self.same_name, self.match]),
            patch("app.generate_summary", return_value=[Claim(text="לפי המקור, מדובר במרצה.", source_ids=[1])]) as generate,
        ):
            result = self.client.post("/api/search", json={"name": "Dana Cohen", "affiliation": "Northern University"})
        self.assertEqual(result.json()["status"], "summarized")
        self.assertEqual(result.json()["claims"][0]["source_ids"], [1])
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual([source.url for source in generate.call_args.args[0]], [self.match.url])

    def test_missing_model_keeps_sources_available(self):
        with patch("app.search_web", return_value=[self.same_name]), patch("app.generate_summary", return_value=None):
            result = self.client.post("/api/search", json={"name": "Dana Cohen"})
        self.assertEqual(result.json()["status"], "model_unavailable")
        self.assertTrue(result.json()["name_only"])
        self.assertEqual(len(result.json()["sources"]), 1)

    def test_rejects_single_name(self):
        result = self.client.post("/api/search", json={"name": "Dana"})
        self.assertEqual(result.status_code, 422)
