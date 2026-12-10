import copy
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import ingest as ing
import expand_corpus as ext
import preview_history_2026 as hist


class Stage061Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=ext.load(ext.PILOT)
        cls.expansion=ext.load(ext.REVIEWED)
        cls.manifest=ext.load(ext.MANIFEST)
        cls.docs={d['number']:d for d in cls.expansion['documents']}
        cls.result=hist.build(cls.base,cls.expansion)

    def test_exact_reviewed_plan(self):
        stmts,new,old=ext.checked_plan(self.base,self.expansion,self.manifest)
        self.assertEqual((len(stmts),len(new),len(old)),(36,40,289))
        self.assertEqual(sum(q==ing.AMENDS for q,_ in stmts),2)
        self.assertTrue(set(r['id'] for r in new).isdisjoint(r['id'] for r in old))
        self.assertTrue(all(r['validity_verified'] is False for r in new))

    def test_boundary_and_footnotes(self):
        d=self.docs['6104-У'];p={x['path']:x for x in d['provisions']}
        self.assertEqual(list(p),['preamble','п. 1','п. 1.1','п. 1.2','п. 2'])
        self.assertFalse(any('6135' in v['text'] or '753‑П' in v['text'] for v in p.values()))
        self.assertEqual(len(d['footnotes']),7)
        self.assertIn('⁴ Собрание законодательства',p['п. 1.1']['text'])
        self.assertIn('части 22⁷ статьи 5',p['preamble']['text'])
        self.assertEqual((p['п. 1.1']['first_page'],p['п. 1.1']['last_page']),(57,58))
        self.assertEqual((p['п. 2']['first_page'],p['п. 2']['last_page']),(58,58))

    def test_7079_pages_and_references(self):
        d=self.docs['7079-У'];p={x['path']:x for x in d['provisions']}
        self.assertEqual(len(p),14)
        self.assertEqual(len(d['footnotes']),2)
        self.assertIn('частью 2¹ статьи 8',p['п. 1.3']['text'])
        self.assertIn('частью 2² статьи 8',p['п. 1.3']['text'])
        self.assertNotIn('64765',p['п. 1.3']['text'])
        self.assertEqual((p['п. 1.3']['first_page'],p['п. 1.3']['last_page']),(31,32))
        self.assertEqual({r['number'] for r in d['footnote_reference_candidates']},{'6104-У','6497-У'})

    def test_history_candidates(self):
        self.assertEqual(len(self.result['changes_2023']),3)
        self.assertEqual(len(self.result['changes_2026']),10)
        self.assertFalse(self.result['reviewed'])
        self.assertFalse(self.result['validity_verified'])
        self.assertEqual(self.result,hist.build(self.base,self.expansion))
        for row in self.result['changes_2026']:
            self.assertEqual(row['effective_on_candidate'],'2026-04-01')
            self.assertEqual(ing.digest(row['before'].encode()),row['before_sha256'])
            self.assertEqual(ing.digest(row['after'].encode()),row['after_sha256'])
            self.assertEqual(len(row['sources']),3)
            self.assertFalse(row['validity_verified'])

    def test_targeted_text_operations(self):
        p={r['path']:r for r in self.result['changes_2026']}
        self.assertIn('Указанные распоряжения применяются',p['п. 1.10']['after'])
        self.assertEqual(p['п. 1.10']['before'].split('\n')[1:4],p['п. 1.10']['after'].split('\n')[1:4])
        self.assertIn('№ 6249‑У',p['п. 1.10']['after'])
        self.assertIn('частью 2² статьи 8',p['п. 1.12']['after'])
        self.assertEqual(p['п. 1.11']['before'].split('\n')[2:],p['п. 1.11']['after'].split('\n')[2:])
        self.assertEqual(p['п. 1.14']['before'].split('\n')[2:],p['п. 1.14']['after'].split('\n')[2:])
        self.assertIn('предусмотренные договором реквизиты перевода,',p['п. 1.20']['after'])
        self.assertTrue(p['п. 2.6']['after'].startswith(p['п. 2.6']['before']+'\n'))
        for path in ['п. 5.6','п. 5.8','п. 7.8','п. 9.2']:
            self.assertEqual(p[path]['after'],p[path]['before'].replace('перечень реквизитов','реквизиты перевода',1))

    def test_tampering_rejected(self):
        corrupted=copy.deepcopy(self.expansion)
        corrupted['documents'][1]['provisions'][2]['text']+='!'
        with self.assertRaisesRegex(ValueError,'fingerprint'):
            hist.build(self.base,corrupted)
        with self.assertRaises(ValueError):
            hist.replace_once('word word','word','new')
        with self.assertRaises(ValueError):
            hist.replace_once('other','word','new')

if __name__=='__main__':unittest.main()
