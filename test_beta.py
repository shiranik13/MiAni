"""Deterministic beta regressions: no network, private data, or API key required."""
import json
import math
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient
from app import app, SearchRequest, Source, diversify, rank_sources, search_web
from page_text import passages, rank_passages, fetch_passages
from retrieval import bm25_scores, tokens, name_quality
from response_writer import write_answer, PersonNotEstablished
from evaluate import evaluate


def source(title, snippet, domain='example.org', id=0):
    return Source(id=id, title=title, snippet=snippet, domain=domain, url=f'https://{domain}/{id}')


def chat(data):
    if 'findings' in data:
        data = {'subject_type': 'person', **data}
    response = Mock()
    response.json.return_value = {'choices': [{'message': {'content': json.dumps(data)}}]}
    return response


class BetaRetrievalTests(unittest.TestCase):
    def setUp(self):
        cache = patch.dict('os.environ', {'MIANI_CACHE_ENABLED': '0'})
        cache.start()
        self.addCleanup(cache.stop)
    def test_offline_metrics_have_known_values(self):
        result = evaluate([{'relevant': ['a'], 'rankings': {'baseline': ['x', 'a'], 'candidate': ['a']}},
                           {'relevant': ['b'], 'rankings': {'baseline': [], 'candidate': ['x', 'b']}}])
        self.assertEqual(result['baseline'], {'P@5': 0.1, 'MRR@5': 0.25})
        self.assertEqual(result['candidate'], {'P@5': 0.2, 'MRR@5': 0.75})

    def test_offline_metrics_reject_inconsistent_comparisons(self):
        with self.assertRaises(ValueError):
            evaluate([{'relevant': [], 'rankings': {'a': []}}, {'relevant': [], 'rankings': {'b': []}}])

    def test_zero_name_candidates_are_removed_even_when_sparse(self):
        ranked = rank_sources(SearchRequest(name='Dana Cohen'), [source('Other Person', 'An unrelated event.')])
        self.assertEqual(ranked, [])

    def test_partial_name_remains_possible_but_is_not_summary_eligible(self):
        ranked = rank_sources(SearchRequest(name='Dana Cohen'), [source('Dana and Cohen', 'Unclear identity.')])
        self.assertEqual(len(ranked), 1)
        self.assertFalse(ranked[0].summary_eligible)

    def test_context_is_not_merged_between_different_sources(self):
        request = SearchRequest(name='Dana Cohen', affiliation='Northern University', field='architecture')
        ranked = rank_sources(request, [source('Dana Cohen', 'Dana Cohen teaches at Northern University.'),
                                        source('Dana Cohen', 'Dana Cohen works in architecture.', 'other.org')])
        self.assertFalse(any(s.summary_eligible for s in ranked))

    def test_best_third_hit_from_same_site_is_not_lost(self):
        request = SearchRequest(name='Dana Cohen', affiliation='Northern University')
        hits = [source('Dana Cohen', 'Dana Cohen works here.', id=i) for i in (1, 2)]
        hits.append(source('Dana Cohen', 'Dana Cohen teaches at Northern University.', id=3))
        ranked = rank_sources(request, hits)
        self.assertTrue(ranked[0].url.endswith('/3'))
        self.assertEqual(len(ranked), 2)

    def test_website_cap_preserves_relevance_order(self):
        seq = [source('A', 'x').model_copy(update={'score': 10}),
               source('B', 'x').model_copy(update={'score': 9}),
               source('C', 'x', 'other.org').model_copy(update={'score': -8})]
        self.assertEqual([s.title for s in diversify(seq, 2)], ['A', 'B'])

    def test_bm25_matches_course_formula(self):
        actual = bm25_scores(['Dana Dana', 'Cohen'], 'Dana')
        norm = 1.2 * (0.25 + 0.75 * 2 / 1.5)
        expected = math.log(2) * 2.2 * 2 / (2 + norm)
        self.assertAlmostEqual(actual[0], expected)
        self.assertEqual(actual[1], 0)

    def test_zero_idf_does_not_discard_matching_passages(self):
        text = 'Dana Cohen teaches science.'
        self.assertEqual(rank_passages({1: [text]}, 'Dana Cohen', names=['Dana Cohen']), [(1, text)])

    def test_unrelated_passage_is_not_reserved(self):
        ranked = rank_passages({1: ['Dana Cohen teaches science.'], 2: ['Unrelated conference report.']},
                               'Dana Cohen', names=['Dana Cohen'])
        self.assertEqual([sid for sid, _ in ranked], [1])

    def test_context_in_other_paragraph_cannot_validate_passage(self):
        ranked = rank_passages({1: ['Dana Cohen attended a conference.', 'Northern University hosted another event.']},
                               'Dana Cohen Northern University', names=['Dana Cohen'], hints=['Northern University'])
        self.assertEqual(ranked, [])

    def test_passage_duplicates_across_websites_are_not_repeated(self):
        text = 'Dana Cohen teaches science.'
        self.assertEqual(len(rank_passages({1: [text], 2: [text]}, 'Dana Cohen', names=['Dana Cohen'])), 1)

    def test_name_survives_word_window_boundary(self):
        chunks = passages(' '.join(['word'] * 149 + ['Dana', 'Cohen'] + ['word'] * 149))
        self.assertTrue(any(name_quality(tokens(chunk), tokens('Dana Cohen')) == 1 for chunk in chunks))
        self.assertTrue(all(len(c.split()) <= 150 for c in chunks))

    def test_complete_sentences_and_context_overlap(self):
        first = ' '.join(['start'] * 75) + '.'
        middle = 'Dana Cohen teaches at Northern University.'
        final = ' '.join(['end'] * 75) + '.'
        chunks = passages(f'{first} {middle} {final}')
        self.assertTrue(all(c.endswith('.') for c in chunks))
        self.assertEqual(sum(middle in c for c in chunks), 2)

    def test_passages_redact_contact_details(self):
        text = 'Dana Cohen contact dana@example.org or +972-50-1234567.'
        self.assertNotIn('dana@example.org', ' '.join(passages(text)))
        self.assertNotIn('1234567', ' '.join(passages(text)))

    def test_search_has_a_finite_attempt_budget(self):
        search = Mock()
        search.text.return_value = []
        search.news.return_value = []
        with patch('app.DDGS') as ddgs, patch('app.search_queries', return_value=[str(i) for i in range(20)]):
            ddgs.return_value.__enter__.return_value = search
            self.assertEqual(search_web(SearchRequest(name='Dana Cohen')), [])
        self.assertEqual(search.text.call_count + search.news.call_count, 8)

    def test_fetch_failure_uses_search_excerpt(self):
        item = source('Dana Cohen', 'Dana Cohen teaches science.', id=1)
        transport = httpx.MockTransport(lambda request: httpx.Response(503))
        client = httpx.AsyncClient(transport=transport)
        with patch('page_text.httpx.AsyncClient', return_value=client):
            self.assertEqual(fetch_passages([item]), {1: [item.snippet]})


class BetaAnswerTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict('os.environ', {'GROQ_API_KEY': '', 'MIANI_CACHE_ENABLED': '0'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.quote = 'Dana Cohen attended a conference.'
        self.evidence = [{'id': 1, 'title': 'Dana Cohen', 'excerpt': self.quote}]

    def finding(self, sentence, quote=None):
        return {'findings': [{'sentence': sentence, 'citations': [{'source_id': 1, 'evidence': quote or self.quote}]}]}

    def test_real_quote_cannot_bypass_support_review(self):
        with patch('response_writer.httpx.post', side_effect=[chat(self.finding('Dana Cohen won the Nobel Prize.')),
                                                            chat({'supported': []})]):
            self.assertEqual(write_answer('Dana Cohen', self.evidence, 'http://model', 'mock'), [])

    def test_supported_sentence_retains_exact_quote(self):
        with patch('response_writer.httpx.post', side_effect=[chat(self.finding(self.quote)), chat({'supported': [1]})]):
            findings = write_answer('Dana Cohen', self.evidence, 'http://model', 'mock')
        self.assertEqual(findings[0].citations[0].evidence, self.quote)

    def test_unavailable_support_review_fails_closed(self):
        with patch('response_writer.httpx.post', side_effect=[chat(self.finding(self.quote)), httpx.ReadTimeout('offline')]):
            self.assertIsNone(write_answer('Dana Cohen', self.evidence, 'http://model', 'mock'))

    def test_title_is_not_accepted_as_passage_evidence(self):
        evidence = [{'id': 1, 'title': 'Dana Cohen won a prize.', 'excerpt': self.quote}]
        with patch('response_writer.httpx.post', return_value=chat(self.finding('Dana Cohen won a prize.', 'Dana Cohen won a prize.'))) as post:
            self.assertEqual(write_answer('Dana Cohen', evidence, 'http://model', 'mock'), [])
        post.assert_called_once()

    def test_model_identified_nonperson_cannot_produce_a_biography(self):
        data = {'subject_type':'not_person', **self.finding(self.quote)}
        with patch('response_writer.httpx.post',return_value=chat(data)) as post:
            with self.assertRaises(PersonNotEstablished):
                write_answer('Dana Cohen',self.evidence,'http://model','mock')
        post.assert_called_once()

    def test_pipeline_retains_warning_and_correct_evidence_mapping(self):
        good = source('Dana Cohen', 'Dana Cohen teaches at Northern University.', id=1)
        possible = source('Dana and Cohen', 'A possible mention.', 'other.org', id=2)
        with patch('app.search_web', return_value=[good, possible]), \
             patch('app.fetch_passages', return_value={1: [good.snippet], 2: [possible.snippet]}), \
             patch('response_writer.httpx.post', side_effect=[chat(self.finding(good.snippet, good.snippet)), chat({'supported': [1]})]):
            response = TestClient(app).post('/api/search', json={'name': 'Dana Cohen', 'affiliation': 'Northern University'})
        result = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(result['status'], 'summarized')
        self.assertTrue(result['weak_match'])
        self.assertEqual(result['claims'][0]['evidence'][0]['source_id'], 1)
        self.assertEqual(result['claims'][0]['evidence'][0]['quote'], good.snippet)
        self.assertFalse(result['sources'][1]['summary_eligible'])

    def test_no_name_match_returns_empty_without_generation(self):
        with patch('app.search_web', return_value=[source('Other Person', 'No identity match.')]), \
             patch('app.compose_answer') as generate:
            result = TestClient(app).post('/api/search', json={'name': 'Dana Cohen'}).json()
        self.assertEqual(result['status'], 'empty')
        generate.assert_not_called()

    def test_validation_rejects_contact_input(self):
        response = TestClient(app).post('/api/search', json={'name': 'Dana Cohen', 'field': 'dana@example.org'})
        self.assertEqual(response.status_code, 422)


if __name__ == '__main__':
    unittest.main()
