import importlib.util
import pathlib
import unittest
import json

spec = importlib.util.spec_from_file_location('ingest', pathlib.Path(__file__).resolve().parents[1] / 'ingest.py')
i = importlib.util.module_from_spec(spec)
spec.loader.exec_module(i)

class Tests(unittest.TestCase):
    def test_parser(self):
        result, warnings = i.parse('Вестник Банка России\nГлава 1. Заголовок\n1.1. Первый пункт\nпродолжение\n1.2. Второй пункт\n')
        self.assertEqual([x['path'] for x in result], ['Глава 1','п. 1.1','п. 1.2'])
        self.assertIn('продолжение', result[1]['text'])
        self.assertFalse(warnings)
    def test_article(self):
        result, warnings = i.parse('Статья 1. Тема\n1. Текст\nСтатья 2. Тема\n1. Другой текст')
        self.assertEqual([x['path'] for x in result], ['Статья 1','Статья 1 / п. 1','Статья 2','Статья 2 / п. 1'])
        self.assertFalse(warnings)
    def test_duplicate(self):
        _, warnings = i.parse('1.1. Текст\n1.1. Повтор')
        self.assertTrue(warnings)
    def test_missing(self):
        _, warnings = i.parse('Только текст')
        self.assertTrue(warnings)
    def test_chunks(self):
        text = 'слово ' * 300
        parts = list(i.chunks(text))
        self.assertTrue(all(len(x)<=500 for x in parts))
        self.assertEqual(' '.join(parts), ' '.join(text.split()))
    def test_plan(self):
        d = json.loads(i.MANIFEST.read_text())
        for doc in d['documents']:
            doc.update(source_sha256='a'*64, retrieved_on='2026-12-07', provisions=[{'path':'п. 1','text':'Тестовый текст для unit-теста'}])
        statements, passages = i.plan(d)
        self.assertEqual(len(statements), 5)
        self.assertEqual(len(passages), 2)
        self.assertFalse(any(x['validity_verified'] for x in passages))
        self.assertEqual(i.plan(d), (statements, passages))
        fields = json.loads((i.ROOT/'infra/opensearch/passages.json').read_text())['mappings']['properties']
        self.assertEqual(set(passages[0]), set(fields)-{'valid_from','valid_to','embedding'})
    def test_number_normalization(self):
        for dash in '-\u2010\u2011\u2012\u2013\u2014\u2212':
            self.assertEqual(i.number('№ 6497' + dash + 'У'), '6497-У')
    def test_reference_filter(self):
        provisions = [{'path':'preamble','text':'№ 6497‑У, № 762‐П, № 762-П'}]
        refs = i.collect_references('6497-У', provisions)
        self.assertEqual([x['number'] for x in refs], ['762-П','762-П'])
    def test_discretionary_breaks(self):
        self.assertEqual(i.normalize('зако\u0002\nна'), 'закона')
        self.assertEqual(i.normalize('преду\u00ad\nсмотрено'), 'предусмотрено')
        self.assertEqual(i.normalize('банк-\nэмитент'), 'банк-\nэмитент')
    def test_page_provenance(self):
        d = json.loads(i.MANIFEST.read_text())
        for doc in d['documents']:
            page = doc['last_page']
            doc.update(source_sha256='a'*64, retrieved_on='2026-12-07',
                       footnotes=[{'page': page, 'text': 'Test note'}],
                       provisions=[{'path': 'п. 1', 'text': 'Тестовый текст',
                                    'first_page': page, 'last_page': page}])
        statements, passages = i.plan(d)
        for doc, row in zip(d['documents'], passages):
            self.assertTrue(row['source_url'].endswith('#page='+str(doc['last_page'])))
        for query, params in statements:
            if query == i.PROVISION:
                self.assertIn('source_first_page', params)
                self.assertEqual(params['source_first_page'], params['source_last_page'])
            if query == i.ACT:
                self.assertEqual(json.loads(params['footnotes_json'])[0]['text'], 'Test note')
        self.assertTrue(all('source_first_page' not in row for row in passages))

    def test_reviewed_pilot(self):
        reviewed = i.PROCESSED / 'pilot.reviewed.json'
        if not reviewed.exists():
            self.skipTest('Historical pilot bundle not installed')
        d = json.loads(reviewed.read_text(encoding='utf-8'))
        i.verify(d)
        self.assertEqual([len(x['provisions']) for x in d['documents']], [149, 6])
        statements, passages = i.plan(d)
        self.assertEqual(len(passages), 289)
        self.assertEqual(len({x['id'] for x in passages}), 289)
        self.assertEqual(sum(q == i.AMENDS for q,p in statements), 1)
        self.assertIn('1.1¹', d['documents'][1]['provisions'][2]['text'])
        self.assertEqual(d['documents'][1]['footnote_reference_candidates'][0]['number'], '6104-У')
        self.assertTrue(all(not row['validity_verified'] for row in passages))

    def test_review_gate(self):
        with self.assertRaisesRegex(ValueError, 'reviewed'):
            i.verify({'reviewed':False})

if __name__ == '__main__':
    unittest.main()
