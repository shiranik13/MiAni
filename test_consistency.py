import concurrent.futures
import threading
import time
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import app as application
from app import Source, SearchRequest, rank_sources
from snapshots import SnapshotCache
from person_profiles import person_signal, generic_people_index
from page_text import rank_passages
from response_writer import DraftFinding, DraftAnswer, distinct_findings, paragraph_flow, parse_draft, exact_evidence
from response_writer import PersonNotEstablished


def finding(sentence):
    return DraftFinding(sentence=sentence, citations=[{'source_id': 1, 'evidence': 'An exact supporting excerpt.'}])


class SnapshotTests(unittest.TestCase):
    def test_repeated_search_uses_an_immutable_snapshot(self):
        cache = SnapshotCache()
        loader = Mock(return_value={'sources': ['a']})
        first, _ = cache.load('query', loader)
        first['sources'].append('changed')
        second, state = cache.load('query', loader)
        self.assertEqual(second, {'sources': ['a']})
        self.assertEqual(state, 'hit')
        loader.assert_called_once()

    def test_empty_is_retryable_not_cached(self):
        cache = SnapshotCache()
        loader = Mock(side_effect=[[], ['recovered']])
        self.assertEqual(cache.load('query', loader)[0], [])
        self.assertEqual(cache.load('query', loader)[0], ['recovered'])

    def test_failure_is_retryable_not_cached(self):
        cache = SnapshotCache()
        loader = Mock(side_effect=[TimeoutError(), ['recovered']])
        with self.assertRaises(TimeoutError):
            cache.load('query', loader)
        self.assertEqual(cache.load('query', loader)[0], ['recovered'])

    def test_stale_positive_survives_temporary_provider_failure(self):
        now = [0]
        cache = SnapshotCache(ttl=5, stale_ttl=20, clock=lambda: now[0])
        cache.load('query', lambda: ['known result'])
        now[0] = 6
        result, state = cache.load('query', Mock(side_effect=TimeoutError()))
        self.assertEqual((result, state), (['known result'], 'stale'))
        now[0] = 21
        with self.assertRaises(TimeoutError):
            cache.load('query', Mock(side_effect=TimeoutError()))

    def test_cache_is_bounded_and_query_specific(self):
        cache = SnapshotCache(capacity=2)
        cache.load('a', lambda: ['A'])
        cache.load('b', lambda: ['B'])
        cache.load('c', lambda: ['C'])
        self.assertEqual(len(cache._items), 2)
        self.assertEqual(cache.load('a', lambda: ['new A'])[0], ['new A'])

    def test_concurrent_identical_requests_use_one_loader(self):
        cache = SnapshotCache()
        calls = []
        def loader():
            calls.append(1)
            time.sleep(.03)
            return ['same']
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(lambda _: cache.load('query', loader)[0], range(8)))
        self.assertEqual(values, [['same']] * 8)
        self.assertEqual(len(calls), 1)


class PersonAndRankingTests(unittest.TestCase):
    def test_original_unquoted_name_cannot_be_starved_by_translated_expansions(self):
        from app import search_queries
        queries = search_queries(SearchRequest(name='דנה כהן', alias='Dana Cohen'), 'Danna Cohen')
        self.assertEqual(queries[0], 'דנה כהן')
        self.assertIn('"דנה כהן"', queries[:2])
    def test_graduate_credit_establishes_person_without_job_title(self):
        self.assertEqual(person_signal('סרטה של דנה כהן התקבל לפסטיבל',
                                       'ברכות לדנה כהן, בוגרת אנימציה, שסרטה התקבל לפסטיבל.', ['דנה כהן']), 1)

    def test_empty_primary_provider_uses_independent_index_within_budget(self):
        from app import _search_web
        hit = {'title':'Dana Cohen — researcher', 'body':'Dana Cohen is a researcher at a university.',
               'href':'https://example.org/dana'}
        search = Mock()
        search.news.return_value = []
        search.text.side_effect = lambda *args, **kwargs: [hit] if kwargs['backend'] == 'brave,mojeek,startpage' else []
        with patch('app.DDGS') as ddgs:
            ddgs.return_value.__enter__.return_value = search
            sources = _search_web(SearchRequest(name='Dana Cohen'))
        self.assertEqual(len(sources), 1)
        self.assertLessEqual(search.text.call_count, 8)
        self.assertEqual(search.text.call_args_list[0].kwargs['backend'], 'yahoo')
        self.assertIn('brave,mojeek,startpage', [call.kwargs['backend'] for call in search.text.call_args_list[:4]])
        from ddgs.engines import ENGINES
        for call in search.text.call_args_list:
            self.assertTrue(set(call.kwargs['backend'].split(',')) <= set(ENGINES['text']))
    def test_ordinary_name_is_searched_on_web_index_before_wikipedia(self):
        from app import _search_web
        hit={'title':'ענבר קציר — עורכת דין','body':'ענבר קציר היא עורכת דין המתמחה במשפט מסחרי.',
             'href':'https://example.org/people/inbar'}
        search=Mock()
        search.news.return_value=[]
        search.text.return_value=[hit]
        with patch('app.DDGS') as ddgs, patch('app.hebrew_profile', return_value=None):
            ddgs.return_value.__enter__.return_value=search
            results=_search_web(SearchRequest(name='ענבר קציר'))
        self.assertEqual(search.text.call_args_list[0].kwargs['backend'],'yahoo')
        self.assertTrue(rank_sources(SearchRequest(name='ענבר קציר'),results))

    def test_wikipedia_discussion_is_not_a_biographical_source(self):
        from app import source_from_hit
        self.assertIsNone(source_from_hit({'href':'https://he.wikipedia.org/wiki/%D7%A9%D7%99%D7%97%D7%94:Name',
                                          'title':'Name','body':'A discussion, not a biography.'}))

    def test_known_profile_can_use_surname_continuation(self):
        first='Dana Cohen is a scientist at Northern University.'
        later='Cohen published a textbook about information retrieval and teaches graduate students.'
        selected=rank_passages({1:[first,later]},'Dana Cohen',names=['Dana Cohen'],profile_ids={1})
        self.assertIn((1,later),selected)

    def test_generic_article_cannot_use_unanchored_surname_continuation(self):
        later='Cohen published a textbook about information retrieval and teaches graduate students.'
        self.assertEqual(rank_passages({1:[later]},'Dana Cohen',names=['Dana Cohen']),[])
    def test_default_backends_are_explicit_and_available(self):
        from ddgs.engines import ENGINES
        self.assertNotIn('auto',application.SEARCH_BACKEND.split(','))
        self.assertTrue(set(application.SEARCH_BACKEND.split(',')) <= set(ENGINES['text']))
    def test_clear_non_people_are_rejected(self):
        cases = [('תל אביב', 'תל אביב היא עיר בישראל.'),
                 ('Dana Cohen Restaurant', 'Dana Cohen Restaurant serves lunch.'),
                 ('Coffee House', 'Coffee House is a company.'),
                 ('נחל אלכסנדר', 'נחל אלכסנדר הוא נחל בישראל.'),
                 ('Northern University', 'Northern University is a university.')]
        for name, text in cases:
            with self.subTest(name=name):
                self.assertEqual(person_signal(name, text, [name]), -1)

    def test_biography_can_mention_a_company_or_city(self):
        self.assertEqual(person_signal('Dana Cohen - software engineer',
                         'Dana Cohen is a software engineer who founded a company.', ['Dana Cohen']), 1)

    def test_hebrew_prefix_does_not_hide_a_person(self):
        self.assertEqual(person_signal('דנה כהן', 'לדנה כהן תפקיד כחוקרת באוניברסיטה.', ['דנה כהן']), 1)

    def test_hebrew_female_academy_member_is_not_a_company(self):
        self.assertEqual(person_signal('עדה יונת','עדה יונת היא חברה באקדמיה הלאומית למדעים.',['עדה יונת']),1)

    def test_role_elsewhere_on_page_does_not_establish_target_is_human(self):
        text = 'Coffee House serves lunch. ' + 'word ' * 100 + 'Dana Cohen is a scientist.'
        self.assertEqual(person_signal('Coffee House', text, ['Coffee House']), 0)

    def test_nonperson_does_not_reach_results(self):
        request = SearchRequest(name='תל אביב')
        source = Source(id=0,title='תל אביב',snippet='תל אביב היא עיר בישראל.',url='https://example.org/city',domain='example.org')
        self.assertEqual(rank_sources(request,[source]), [])

    def test_ranking_ties_are_independent_of_provider_arrival_order(self):
        sources = [Source(id=0,title='Dana Cohen',snippet='Dana Cohen teaches science.',
                          url=f'https://{site}.org/profile',domain=f'{site}.org') for site in ['c','a','b']]
        request = SearchRequest(name='Dana Cohen')
        self.assertEqual([s.url for s in rank_sources(request,sources)],
                         [s.url for s in rank_sources(request,list(reversed(sources)))])

    def test_related_biographical_paragraph_is_not_lost_for_missing_repeated_affiliation(self):
        first = 'Dana Cohen is a scientist at Northern University.'
        later = 'Dana Cohen won a teaching award for her research.'
        result = rank_passages({1:[first,later]},'Dana Cohen Northern University',
                               names=['Dana Cohen'],hints=['Northern University'])
        self.assertIn((1,later),result)


class ParagraphTests(unittest.TestCase):
    def test_empty_review_form_is_not_a_biographical_source(self):
        self.assertTrue(generic_people_index('חוות דעת על דנה כהן | ביז',
                                            'הוספת חוות דעת על דנה כהן. עוד אין כאן חוות דעת.'))
        self.assertFalse(generic_people_index('דנה כהן — מדריכת הורים',
                                             'דנה כהן היא מדריכת הורים מוסמכת. לקוחות ממליצים.'))
    def test_localized_name_indexes_excluded_but_individual_records_kept(self):
        self.assertTrue(generic_people_index('História da família de Moshe Hakman', 'Acesse nossa coleção',
                                            'https://www.myheritage.com.br/names/moshe_hakman'))
        self.assertFalse(generic_people_index('Moshe Hakman, 1930–2020', 'Moshe Hakman was a teacher.',
                                             'https://www.myheritage.com/research/collection-1/record-234'))
    def test_hebrew_past_verb_does_not_get_nominal_copula(self):
        result = paragraph_flow([finding('משה הקמן הוא שימש במשך שנים כרכז מגמת קולנוע.')], 'משה הקמן')
        self.assertEqual(result[0].sentence, 'משה הקמן שימש במשך שנים כרכז מגמת קולנוע.')
        nominal = paragraph_flow([finding('משה הקמן הוא מנהל בית ספר בחיפה.')], 'משה הקמן')
        self.assertEqual(nominal[0].sentence, 'משה הקמן הוא מנהל בית ספר בחיפה.')

    def test_template_indexes_do_not_compete_with_a_biography(self):
        request = SearchRequest(name='Moshe Hakman')
        sources = [Source(id=i, title=title, snippet=text, url=f'https://example.org/{i}', domain='example.org')
                   for i, (title, text) in enumerate([
                       ('Search Moshe Hakman Obituaries and Funeral Services', 'Search all death notices.'),
                       ('Moshe Hakman Family History & Historical Records', 'Access our collection of historical records.'),
                       ('Histoire familiale et données historiques sur Moshe Hakman', 'Commencez votre voyage.'),
                       ('Moshe Hakman – University', 'Moshe Hakman is a teacher and school director.'),
                       ('Moshe Hakman obituary, 1930–2020', 'Moshe Hakman was a teacher born in 1930.'),
                   ], 1)]
        self.assertEqual({s.url for s in rank_sources(request, sources)},
                         {'https://example.org/4', 'https://example.org/5'})

    def test_each_eligible_source_can_contribute_before_extra_passages(self):
        pages = {sid: [f'Dana Cohen is a researcher. Research topic {sid} number {i}.' for i in range(3)]
                 for sid in range(1, 6)}
        selected = rank_passages(pages, 'Dana Cohen researcher', names=['Dana Cohen'])
        self.assertEqual({sid for sid, _ in selected}, set(range(1, 6)))
        self.assertEqual(len(selected), 8)

    def test_typography_differences_preserve_original_quote(self):
        source='Her work on Babbage’s general-purpose engine was important.'
        quote="Her work on Babbage's general purpose engine was important."
        self.assertEqual(exact_evidence(source,quote),source)

    def test_changed_quote_words_are_not_accepted(self):
        self.assertEqual(exact_evidence('Dana Cohen attended a conference.','Dana Cohen won a prize.'),'')
    def test_malformed_finding_does_not_discard_valid_facts(self):
        import json
        good=finding('Dana Cohen is a scientist.').model_dump()
        result=parse_draft(json.dumps({'subject_type':'person','findings':[{'sentence':'bad'},good]}))
        self.assertEqual(len(result.findings),1)

    def test_longer_identity_lead_and_exact_quote_are_accepted(self):
        import json
        good=finding('Dana Cohen is a scientist.').model_dump()
        good['sentence']='Dana Cohen is a researcher. ' + 'Her work focuses on information retrieval. ' * 5
        good['citations'][0]['evidence']='Exact source text. ' * 30
        result=parse_draft(json.dumps({'subject_type':'human','findings':[good]}))
        self.assertEqual(result.subject_type,'person')
        self.assertEqual(len(result.findings),1)
    def test_exact_and_near_duplicate_facts_are_removed(self):
        facts = [finding('Dana Cohen is a researcher at Northern University.'),
                 finding('Dana Cohen is a researcher at Northern University!')]
        self.assertEqual(len(distinct_findings(facts,'Dana Cohen')),1)

    def test_changed_numbers_and_negation_are_not_silently_collapsed(self):
        facts = [finding('Dana Cohen won an award in 2020.'),finding('Dana Cohen won an award in 2021.'),
                 finding('Dana Cohen did not win an award in 2021.')]
        self.assertEqual(len(distinct_findings(facts,'Dana Cohen')),3)

    def test_intro_uses_exact_name_and_followup_uses_supported_pronoun(self):
        facts = [finding('דנה לוי היא חוקרת באוניברסיטת הצפון.'),finding('דנה לוי מלמדת אחזור מידע לתואר ראשון.')]
        result = paragraph_flow(facts,'דנה לוי')
        self.assertTrue(result[0].sentence.startswith('דנה לוי היא'))
        self.assertTrue(result[1].sentence.startswith('היא מלמדת'))

    def test_gender_is_not_guessed_from_name(self):
        result = paragraph_flow([finding('Research focuses on information retrieval.')],'Dana Cohen')
        self.assertTrue(result[0].sentence.startswith('Dana Cohen:'))
        self.assertNotIn(' she ',result[0].sentence)

    def test_missing_human_confirmation_is_uncertain(self):
        self.assertEqual(DraftAnswer(findings=[]).subject_type,'uncertain')


class ReportCacheTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict('os.environ', {'MIANI_CACHE_ENABLED':'1'})
        self.env.start()
        self.addCleanup(self.env.stop)
        application.REPORT_SNAPSHOTS.clear()
        application.SEARCH_SNAPSHOTS.clear()
        application.EVIDENCE_SNAPSHOTS.clear()
        self.client = TestClient(application.app)

    def test_successful_report_is_stable_across_repeated_requests(self):
        report={'status':'summarized','claims':[{'text':'Dana Cohen is a scientist.'}],'sources':[{'id':1}]}
        with patch('app.build_report',return_value=report) as build:
            first=self.client.post('/api/search',json={'name':'Dana Cohen'})
            second=self.client.post('/api/search',json={'name':'Dana Cohen'})
        self.assertEqual(first.json(),second.json())
        self.assertEqual(second.headers['X-Result-Cache'],'hit')
        build.assert_called_once()

    def test_empty_and_model_failure_do_not_block_recovery(self):
        values=[{'status':'empty','sources':[],'claims':[]},
                {'status':'model_unavailable','sources':[{'id':1}],'claims':[]},
                {'status':'summarized','sources':[{'id':1}],'claims':[{'text':'Dana Cohen is a scientist.'}]}]
        with patch('app.build_report',side_effect=values):
            results=[self.client.post('/api/search',json={'name':'Dana Cohen'}).json()['status'] for _ in range(3)]
        self.assertEqual(results,['empty','model_unavailable','summarized'])

    def test_model_recovery_does_not_change_the_retrieved_evidence(self):
        source = Source(id=1,title='Dana Cohen',snippet='Dana Cohen is a scientist.',
                        url='https://example.org/profile',domain='example.org')
        with patch('app.retrieve_evidence',return_value=([source],[(1,source.snippet)])) as retrieve, \
             patch('app.compose_answer',return_value=None) as compose:
            first=self.client.post('/api/search',json={'name':'Dana Cohen'}).json()
            second=self.client.post('/api/search',json={'name':'Dana Cohen'}).json()
        self.assertEqual(first['sources'],second['sources'])
        retrieve.assert_called_once()
        self.assertEqual(compose.call_count,2)

    def test_nonhuman_sources_are_not_shown_as_possible_people(self):
        source=Source(id=1,title='Tel Aviv',snippet='Tel Aviv is a city.',url='https://example.org/city',domain='example.org')
        with patch('app.retrieve_evidence',return_value=([source],[(1,source.snippet)])), \
             patch('app.compose_answer',side_effect=PersonNotEstablished('not_person')):
            result=self.client.post('/api/search',json={'name':'Tel Aviv'}).json()
        self.assertEqual(result['status'],'unconfirmed_person')
        self.assertEqual(result['sources'],[])

    def test_empty_model_attempt_recovers_inside_the_same_request(self):
        from app import Claim
        source=Source(id=1,title='Dana Cohen',snippet='Dana Cohen is a scientist.',
                      url='https://example.org/profile',domain='example.org',person_signal=1,summary_eligible=True)
        with patch('app.retrieve_evidence',return_value=([source],[(1,source.snippet)])) as retrieve, \
             patch('app.compose_answer',side_effect=[[],[Claim(text=source.snippet,source_ids=[1])]]) as compose:
            first=self.client.post('/api/search',json={'name':'Dana Cohen'})
            second=self.client.post('/api/search',json={'name':'Dana Cohen'})
        self.assertEqual(first.json()['status'],'summarized')
        self.assertEqual(first.json(),second.json())
        self.assertEqual(second.headers['X-Result-Cache'],'hit')
        self.assertEqual(compose.call_count,2)
        retrieve.assert_called_once()


if __name__=='__main__':
    unittest.main()
