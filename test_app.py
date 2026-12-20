import unittest
import json
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app import Claim, SearchRequest, Source, app, rank_sources
from response_writer import write_answer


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
        with patch("app.search_web", return_value=[self.same_name]), patch("app.compose_answer") as generate:
            result = self.client.post("/api/search", json={"name": "Dana Cohen", "affiliation": "Northern University"})
        self.assertEqual(result.json()["status"], "weak_match")
        generate.assert_not_called()

    def test_generated_summary_only_receives_sources_with_the_requested_context(self):
        with (
            patch("app.search_web", return_value=[self.same_name, self.match]),
            patch("app.compose_answer", return_value=[Claim(
                text="דנה כהן מרצה באוניברסיטה.",
                source_ids=[1],
            )]) as generate,
        ):
            result = self.client.post("/api/search", json={"name": "Dana Cohen", "affiliation": "Northern University"})
        self.assertEqual(result.json()["status"], "summarized")
        self.assertEqual(result.json()["claims"][0]["source_ids"], [1])
        self.assertEqual(result.json()["claims"][0]["text"], "דנה כהן מרצה באוניברסיטה.")
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual([source.url for source in generate.call_args.args[1]], [self.match.url])

    def test_missing_model_keeps_sources_available(self):
        with patch("app.search_web", return_value=[self.same_name]), patch("app.compose_answer", return_value=None):
            result = self.client.post("/api/search", json={"name": "Dana Cohen"})
        self.assertEqual(result.json()["status"], "model_unavailable")
        self.assertTrue(result.json()["name_only"])
        self.assertEqual(len(result.json()["sources"]), 1)

    def test_rejects_single_name(self):
        result = self.client.post("/api/search", json={"name": "Dana"})
        self.assertEqual(result.status_code, 422)

    def test_answer_keeps_verified_source_ids_separate_from_plain_text(self):
        excerpt = "דנה כהן הציגה בכנס מדעי המחשב פרויקט על מנועי חיפוש."
        supporting_excerpt = "דנה כהן חוקרת אחזור מידע."
        valid = {
            "sentence": "דנה כהן חוקרת אחזור מידע והציגה פרויקט על מנועי חיפוש [[source]] [2].",
            "citations": [
                {"source_id": 1, "evidence": excerpt},
                {"source_id": 2, "evidence": supporting_excerpt},
            ],
        }
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps({
            "findings": [
                {**valid, "citations": [{"source_id": 1, "evidence": "המילים האלה כלל לא מופיעות בקטע"}]},
                valid,
            ],
        })}}]}
        with patch("response_writer.httpx.post", return_value=response):
            answer = write_answer(
                "דנה כהן",
                [
                    {"id": 1, "title": "כנס מדעי המחשב", "excerpt": excerpt},
                    {"id": 2, "title": "אחזור מידע", "excerpt": supporting_excerpt},
                ],
                "http://localhost/model",
                "local-test",
            )
        self.assertEqual(len(answer), 1)
        self.assertEqual(answer[0].sentence, "דנה כהן חוקרת אחזור מידע והציגה פרויקט על מנועי חיפוש.")
        self.assertEqual([citation.source_id for citation in answer[0].citations], [1, 2])

    def test_groq_key_selects_cloud_provider_without_using_local_url(self):
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": '{"findings":[]}'}}]}
        with (
            patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}),
            patch("response_writer.httpx.post", return_value=response) as post,
        ):
            answer = write_answer("Dana Cohen", [], "http://localhost/model", "local-test")
        self.assertEqual(answer, [])
        self.assertEqual(post.call_args.args[0], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "Bearer test-key"})
        self.assertEqual(post.call_args.kwargs["json"]["model"], "openai/gpt-oss-120b")
        self.assertNotIn("chat_template_kwargs", post.call_args.kwargs["json"])
