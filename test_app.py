import unittest
import json
from unittest.mock import Mock, patch
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import Claim, SearchRequest, Source, app, rank_sources
from response_writer import write_answer
from page_text import passages, rank_passages


def sample(title: str, slug: str, snippet: str) -> Source:
    return Source(id=0, title=title, url=f"https://example.org/{slug}", domain="example.org", snippet=snippet)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.same_name = sample("Dana Cohen", "architect", "Dana Cohen is an architect.")
        self.match = sample("Dana Cohen", "university", "Dana Cohen teaches at Northern University.")
        self.unrelated = sample("David Cohen and Dana Levi", "event", "Participants in a seminar.")

    def test_ranking_prioritizes_context_and_keeps_weak_matches_when_sparse(self):
        request = SearchRequest(name="Dana Cohen", affiliation="Northern University")
        ranked = rank_sources(request, [self.same_name, self.unrelated, self.match])
        self.assertEqual([source.url for source in ranked], [self.match.url, self.same_name.url, self.unrelated.url])
        self.assertEqual(ranked[0].matched_hints, ["Northern University"])

    def test_terms_in_every_candidate_have_zero_idf_and_preserve_search_order(self):
        request = SearchRequest(name="דנה כהן", field="היסטוריה")
        first = sample("דנה כהן", "first", "דנה כהן מרצה באוניברסיטה")
        repeated = sample("דנה כהן", "second", "דנה כהן דנה כהן")
        ranked = rank_sources(request, [first, repeated])
        self.assertEqual([source.url for source in ranked], [first.url, repeated.url])

    def test_partial_context_can_generate(self):
        with (patch("app.search_web", return_value=[self.same_name]),
              patch("app.fetch_passages", return_value={1: [self.same_name.snippet]}),
              patch("app.compose_answer", return_value=[]) as generate):
            result = self.client.post("/api/search", json={"name": "Dana Cohen", "affiliation": "Northern University"})
        self.assertEqual(result.json()["status"], "weak_match")
        generate.assert_called_once()

    def test_summary_receives_partial_context_sources(self):
        with (
            patch("app.search_web", return_value=[self.same_name, self.match]),
            patch("app.fetch_passages", return_value={1: [self.match.snippet], 2: [self.same_name.snippet]}),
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
        self.assertEqual([source.url for source in generate.call_args.args[1]], [self.match.url, self.same_name.url])
        self.assertEqual(result.json()["source_count"], 2)
        self.assertEqual(result.json()["domain_count"], 1)

    def test_missing_model_keeps_sources_available(self):
        with (patch("app.search_web", return_value=[self.same_name]),
              patch("app.fetch_passages", return_value={1: [self.same_name.snippet]}),
              patch("app.compose_answer", return_value=None)):
            result = self.client.post("/api/search", json={"name": "Dana Cohen"})
        self.assertEqual(result.json()["status"], "model_unavailable")
        self.assertTrue(result.json()["name_only"])
        self.assertEqual(len(result.json()["sources"]), 1)

    def test_rejects_single_name(self):
        result = self.client.post("/api/search", json={"name": "Dana"})
        self.assertEqual(result.status_code, 422)

    def test_name_variants_and_url_normalization(self):
        from app import canonical_url, name_quality, tokens
        name = tokens("בנימין נתניהו")
        self.assertGreaterEqual(name_quality(tokens("נתניהו, בנימין"), name), 0.8)
        self.assertGreaterEqual(name_quality(tokens("לבנימין נתניהו"), name), 0.8)
        self.assertEqual(canonical_url("https://example.org/p?id=2&utm_source=x#top"),
                         "https://example.org/p?id=2")

    def test_passages_rank_across_sources(self):
        chunks = passages(" ".join(["word"] * 260))
        self.assertTrue(all(100 <= len(chunk.split()) <= 150 for chunk in chunks))
        ranked = rank_passages({1: ["unrelated text"], 2: ["Dana Cohen teaches at university"]}, "Dana Cohen")
        self.assertEqual([sid for sid, _ in ranked], [2, 1])

    def test_search_retries_and_limits_domain_duplicates(self):
        from ddgs.exceptions import DDGSException
        from app import search_web
        hits = [{"href": f"https://example.org/{n}?utm_source=test", "title": "Dana Cohen",
                 "body": "Dana Cohen teaches."} for n in range(3)]
        hits.append({"href": "https://another.org/person", "title": "Dana Cohen", "body": "Dana Cohen teaches."})
        search = Mock()
        search.news.return_value = []
        search.text.side_effect = [DDGSException("temporary"), hits, [], [], []]
        with (patch("app.DDGS") as ddgs, patch("app.search_queries", return_value=["Dana Cohen"]),
              patch("app.time.sleep")):
            ddgs.return_value.__enter__.return_value = search
            results = search_web(SearchRequest(name="Dana Cohen"))
        self.assertEqual(len(results), 3)
        self.assertEqual(sum(s.domain == "example.org" for s in results), 2)
        self.assertEqual(search.text.call_args_list[0].kwargs["max_results"], 15)
        self.assertEqual(search.news.call_count, 2)

    def test_automatic_context_prefers_matching_wikipedia_and_respects_user_context(self):
        from app import automatic_context
        wiki = Source(id=0, title="Dana Cohen", url="https://en.wikipedia.org/wiki/Dana",
                      domain="wikipedia.org", snippet="Dana Cohen is a physicist and university researcher.")
        other = sample("Dana Cohen", "other", "Dana Cohen is a professional athlete.")
        terms = automatic_context(SearchRequest(name="Dana Cohen"), [other, wiki])
        self.assertIn("physicist", terms)
        self.assertNotIn("athlete", terms)
        self.assertEqual(automatic_context(SearchRequest(name="Dana Cohen", field="Physics"), [wiki]), [])

    def test_news_date_and_title_are_preserved_on_duplicate(self):
        from app import clean_title, freshness_bonus, publication_date, search_web
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).isoformat()
        self.assertEqual(clean_title("Dana Cohen - WikipediaDana Cohen - LinkedIn"), "Dana Cohen - Wikipedia")
        self.assertIsNone(publication_date("not a date"))
        self.assertGreater(freshness_bonus(today), 0)
        self.assertEqual(freshness_bonus("2999-01-01"), 0)
        web = {"href": "https://example.org/article", "title": "Original title", "body": "Dana Cohen teaches."}
        news = {"url": "https://example.org/article?utm_source=x", "title": "News title",
                "body": "Dana Cohen teaches.", "date": today}
        search = Mock()
        search.text.return_value = [web]
        search.news.return_value = [news]
        with (patch("app.DDGS") as ddgs, patch("app.search_queries", return_value=["Dana Cohen"])):
            ddgs.return_value.__enter__.return_value = search
            result = search_web(SearchRequest(name="Dana Cohen"))
        self.assertEqual(result[0].title, "Original title")
        self.assertEqual(result[0].kind, "news")
        self.assertIsNotNone(result[0].published_at)

    def test_conflict_requires_two_distinct_documents(self):
        response = Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps({"findings": [{
            "sentence": "Sources disagree on the year of birth.",
            "conflict": True,
            "citations": [{"source_id": 1, "evidence": "born in 1980"},
                          {"source_id": 2, "evidence": "born in 1981"}],
        }]})}}]}
        sources = [{"id": 1, "document_id": 7, "title": "Biography", "excerpt": "Dana was born in 1980."},
                   {"id": 2, "document_id": 7, "title": "Biography", "excerpt": "Dana was born in 1981."}]
        with patch("response_writer.httpx.post", return_value=response):
            self.assertEqual(write_answer("Dana Cohen", sources, "http://localhost/model", "test"), [])
            sources[1]["document_id"] = 8
            findings = write_answer("Dana Cohen", sources, "http://localhost/model", "test")
        self.assertTrue(findings[0].conflict)

    def test_passage_citations_map_back_to_source_ids(self):
        from app import compose_answer
        finding = SimpleNamespace(sentence="Dana Cohen teaches.",
                                  citations=[SimpleNamespace(source_id=2)])
        sources = [self.match.model_copy(update={"id": 1}), self.same_name.model_copy(update={"id": 2})]
        with patch("app.write_answer", return_value=[finding]):
            claims = compose_answer(SearchRequest(name="Dana Cohen"), sources,
                                    [(2, "first passage"), (1, "second passage")])
        self.assertEqual(claims[0].source_ids, [1])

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
