import copy
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import publish_history as h
import ingest as ing
import expand_corpus as ext

class Stage07Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base,cls.exp,cls.manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
        cls.ed,cls.records,cls.rows,cls.links,cls.old,cls.extra=h.build(cls.base,cls.exp,cls.manifest)

    def active(self,path,d):
        return [r for r in self.records if r['path']==path and r['valid_from']<=d<r['valid_to']]

    def test_counts_and_unchanged_publications(self):
        self.assertEqual((len(self.ed),len(self.records),len(self.rows),len(self.old),len(self.extra)),(3,151,302,289,40))
        self.assertEqual(len({r['path'] for r in self.records}),139)
        self.assertFalse(any(r['validity_verified'] for r in self.old+self.extra))
        self.assertTrue(all(r['validity_verified'] for r in self.rows))
        self.assertFalse({p['id'] for p in self.rows}&{p['id'] for p in self.old+self.extra})

    def test_half_open_boundaries(self):
        for path,day_before,day_of in [('п. 1.3','2023-08-10','2023-08-11'),('п. 1.12','2026-03-31','2026-04-01')]:
            x,=self.active(path,day_before);y,=self.active(path,day_of)
            self.assertEqual(x['valid_to'],y['valid_from']);self.assertNotEqual(x['id'],y['id']);self.assertEqual(y['prior_version_id'],x['id'])
        self.assertFalse(self.active('п. 1.1¹','2023-08-10'));self.assertEqual(len(self.active('п. 1.1¹','2023-08-11')),1)
        self.assertFalse(self.active('п. 5.4','2022-03-31'));self.assertFalse(self.active('п. 5.4','2026-12-10'))
        self.assertEqual(len(self.active('п. 5.4','2026-12-09')),1)

    def test_at_most_one_version_per_provision(self):
        for day,n in [('2022-04-01',138),('2022-05-01',138),('2023-08-10',138),('2023-08-11',139),('2026-03-31',139),('2026-04-01',139),('2026-12-09',139)]:
            rows=[r for r in self.records if r['valid_from']<=day<r['valid_to']]
            self.assertEqual(len(rows),n);self.assertEqual(len({r['provision_id'] for r in rows}),n)

    def test_provenance(self):
        old,=self.active('п. 1.12','2026-03-31');new,=self.active('п. 1.12','2026-04-01')
        self.assertEqual(len(old['source_version_ids']),2)
        self.assertEqual(len(new['source_version_ids']),3)
        self.assertEqual(new['prior_version_id'],old['id'])
        self.assertIn('Альбом электронных сообщений',new['text'])
        self.assertNotIn('Альбом электронных сообщений',old['text'])
        self.assertIn('7079',new['sources_json'])
        stmts=h.graph_plan(self.ed,self.records,self.links)
        self.assertEqual(sum(q==h.SUPERSEDES for q,_ in stmts),12)
        self.assertEqual(len(self.links),1)

    def test_input_tampering(self):
        corrupted=copy.deepcopy(self.exp);corrupted['documents'][1]['provisions'][2]['text']+='!'
        with self.assertRaisesRegex(ValueError,'fingerprint'):h.build(self.base,corrupted,self.manifest)

    def test_deterministic(self):
        self.assertEqual((self.ed,self.records,self.rows,self.links,self.old,self.extra),h.build(self.base,self.exp,self.manifest))

    def test_index_integrity_detects_missing_or_wrong(self):
        p=copy.deepcopy(self.rows[0]);p['embedding']=[0.1]*384
        with patch.object(h,'all_hits',return_value=[{'_id':p['id'],'_source':p}]):
            h.verify_index(h.INDEX,[p])
            with self.assertRaisesRegex(ValueError,'ID mismatch'):h.verify_index(h.INDEX,self.rows)
        wrong=copy.deepcopy(p);wrong['valid_to']='2022-04-02'
        with patch.object(h,'all_hits',return_value=[{'_id':p['id'],'_source':wrong}]):
            with self.assertRaisesRegex(ValueError,'payload mismatch'):h.verify_index(h.INDEX,[p])

if __name__=='__main__':unittest.main()
