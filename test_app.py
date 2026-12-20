import unittest
import json
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app import (SearchRequest, Source, app, canonical_url, generate_summary, name_quality,
                 rank_sources, search_queries, tokens)
from evaluate import evaluate, metrics


def sample(title, slug, snippet):
    return Source(id=0, title=title, url=f"https://example.org/{slug}",
                  domain="example.org", snippet=snippet)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.other = sample("Dana Cohen", "architect", "Dana Cohen is an architect.")
        self.match = sample("Dana Cohen", "university", "Dana Cohen teaches at Northern University.")
        self.unrelated = sample("David Cohen and Dana Levi", "event", "Participants in a seminar.")

    def test_name_variants(self):
        name = tokens("דנה כהן")
        for text in ("כהן, דנה", 'ד"ר דנה כהן', "לדנה כהן", 'ד"ר כהן דנה'):
            self.assertGreaterEqual(name_quality(tokens(text), name), 0.65, text)
        self.assertEqual(name_quality(tokens("דנה לוי ודוד כהן"), name), 0)
        self.assertEqual(name_quality(tokens("דנה לוי ודוד כהן"), name), 0)

    def test_context_aliases_and_query_expansion(self):
        request = SearchRequest(name="דנה כהן", alias="Dana Cohen", affiliation="אוניברסיטת חיפה")
        self.assertIn('"Dana Cohen" "University of Haifa"', search_queries(request))
        source = sample("Dana Cohen", "haifa", "Dana Cohen teaches at Univ. of Haifa.")
        ranked = rank_sources(request, [self.other, source])
        self.assertEqual(ranked[0].url, source.url)
        self.assertEqual(ranked[0].matched_hints, [request.affiliation])

    def test_canonical_url_preserves_content_parameters(self):
        self.assertEqual(canonical_url("https://example.org/p?id=2&utm_source=x#section"),
                         "https://example.org/p?id=2")
        self.assertNotEqual(canonical_url("https://example.org/p?id=2"),
                            canonical_url("https://example.org/p?id=3"))

    def test_ranking_modes(self):
        request = SearchRequest(name="Dana Cohen", affiliation="Northern University")
        sources = [self.other, self.unrelated, self.match]
        self.assertEqual(rank_sources(request, sources, "baseline")[0].url, self.other.url)
        ranked = rank_sources(request, sources)
        self.assertEqual(ranked[0].url, self.match.url)
        self.assertNotIn(self.unrelated.url, [s.url for s in ranked])
        for mode in ("bm25", "context"):
            self.assertTrue(rank_sources(request, sources, mode))

    def test_partial_context_reaches_summary(self):
        with (patch("app.search_web", return_value=[self.other]),
              patch("app.generate_summary", return_value=[]) as generate):
            response = self.client.post("/api/search", json={
                "name": "Dana Cohen", "affiliation": "Northern University"})
        self.assertEqual(response.json()["status"], "weak_match")
        self.assertEqual(len(generate.call_args.args[0]), 1)

    def test_missing_model_keeps_sources(self):
        with (patch("app.search_web", return_value=[self.match]),
              patch("app.generate_summary", return_value=None)):
            response = self.client.post("/api/search", json={"name": "Dana Cohen"})
        self.assertEqual(response.json()["status"], "model_unavailable")
        self.assertEqual(len(response.json()["sources"]), 1)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_rejects_single_name(self):
        self.assertEqual(self.client.post("/api/search", json={"name": "Dana"}).status_code, 422)

    def test_summary_requires_a_verbatim_evidence_excerpt(self):
        payload = {"claims": [
            {"text": "דנה מרצה", "source_ids": [1], "evidence": self.match.snippet},
            {"text": "טענה אחרת", "source_ids": [1], "evidence": "This text is absent from the source."}
        ]}
        response = MagicMock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps(payload)}}]}
        with patch("app.httpx.Client") as client:
            client.return_value.__enter__.return_value.post.return_value = response
            claims = generate_summary([self.match.model_copy(update={"id": 1})], SearchRequest(name="Dana Cohen"))
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0].evidence, self.match.snippet)

    def test_metrics_and_evaluation(self):
        labels = {self.other.url: 0, self.match.url: 2}
        result = metrics([self.other.url, self.match.url], labels, 5)
        self.assertEqual(result["P@5"], 0.2)
        self.assertEqual(result["MRR@5"], 0.5)
        self.assertLess(result["NDCG@5"], 1)
        record = {"request": {"name": "Dana Cohen"}, "sources": [
            self.other.model_dump(), self.match.model_dump()], "labels": labels}
        self.assertIn("hybrid", evaluate(record))


if __name__ == "__main__":
    unittest.main()
