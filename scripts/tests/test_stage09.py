import copy
import sys
from pathlib import Path
import unittest
from unittest.mock import patch
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import publish_thematic as t
import expand_corpus as ext
import ingest as ing
import publish_history as hist
import publish_relations as rel
import prepare_thematic as theme

class Stage09Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base,cls.exp,cls.manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
        cls.profile,cls.data,cls.spec=ext.load(rel.MANIFEST),ext.load(t.REVIEWED),ext.load(theme.MANIFEST)
        cls.plan=t.build(cls.base,cls.exp,cls.manifest,cls.profile,cls.data,cls.spec)
    def build(self,d):return t.build(self.base,self.exp,self.manifest,self.profile,d,self.spec)
    def test_counts_and_unchanged_previous(self):
        p=self.plan;self.assertEqual(len(p['new']),193);self.assertEqual(len(p['old']),329);self.assertEqual(len(p['history'][2]),302)
        self.assertEqual(len({x['id'] for x in p['new']+p['old']}),522)
        self.assertEqual(Counter(x['number_normalized'] for x in p['new']),{'5286-У':11,'2945-У':44,'499-П':138})
        self.assertEqual(p,self.build(self.data));self.assertTrue(all(not x['validity_verified'] for x in p['new']))
    def test_document_boundaries_and_path_prefix(self):
        d=self.plan['docs'];self.assertNotIn('5301', ' '.join(x['text'] for x in d['5286-У']['provisions']))
        self.assertTrue(all(p['first_page']==p['last_page']==37 for p in d['5286-У']['provisions']))
        self.assertEqual(sum(' / реквизит ' in p['path'] for p in d['2945-У']['provisions']),20)
        self.assertTrue(all(any(p['path']==f'Приложение {a} / п. 1' for p in d['499-П']['provisions']) for a in [1,2,3]))
        self.assertIn('5¹ статьи 70',d['5286-У']['provisions'][0]['text'])
        self.assertTrue(any('7³ Федерального закона' in p['text'] for p in d['499-П']['provisions']))
    def test_appendix_parent_edges(self):
        d=self.plan['docs']['2945-У'];a=ing.act_id(d)
        edges={p['child']:p['parent'] for q,p in self.plan['graph'] if q==ing.CONTAINS}
        self.assertEqual(edges[ing.stable(a,'Приложение 1 / реквизит 24')],ing.stable(a,'Приложение 1'))
    def test_resolutions_and_evidence(self):
        p=self.plan;self.assertEqual(len(p['aliases']),2);self.assertEqual(len(p['links']),9)
        self.assertEqual(set(p['aliases'].values()),{ing.act_id(p['docs'][n]) for n in ['5286-У','2945-У']})
        for s,k,v,label,props in p['links']:
            d=next(x for x in p['docs'].values() if ing.act_id(x)==s);p0=next(x for x in d['provisions'] if x['path']==props['source_path']);self.assertIn(props['evidence'],p0['text']);self.assertEqual(props['source_version_id'],hist.version_id(d,p0))
    def test_refuse_unreviewed_duplicate_and_changed_metadata(self):
        for field in ['unreviewed','duplicate','manifest']:
            b=copy.deepcopy(self.data)
            if field=='unreviewed':b['reviewed']=False
            if field=='duplicate':b['documents'][0]['provisions'][1]['path']='preamble'
            if field=='manifest':b['documents'][0]['title']='different'
            with self.assertRaises(ValueError):self.build(b)
    def test_link_verification(self):
        p=self.plan;aliases=[list(x) for x in p['aliases'].items()];edges=[[s,k,v,props] for s,k,v,_,props in p['links']]
        with patch.object(t,'read',side_effect=[aliases,edges]):t.check_links(p,'x',True)
        with patch.object(t,'read',side_effect=[aliases[:-1],edges]):
            with self.assertRaisesRegex(ValueError,'Incomplete'):t.check_links(p,'x',True)
        with patch.object(t,'read',side_effect=[[['bad','bad']],edges]):
            with self.assertRaisesRegex(ValueError,'Conflicting'):t.check_links(p,'x')
    def test_index_retries_do_not_replace_passages(self):
        # Preflight rejects unknown ids before issuing graph or bulk writes.
        p=self.plan
        with patch.object(hist,'all_hits',return_value=[{'_id':'unexpected','_source':{}}]):
            with self.assertRaisesRegex(ValueError,'Unexpected index IDs'):t.check_publications(p,'x')
        # An unchanged full corpus is verified without rewriting it.
        rows=[{'_id':r['id'],'_source':{**r,'embedding':[0.0]*384}} for r in p['old']+p['new']]
        with patch.object(hist,'all_hits',return_value=rows),patch.object(t,'read',return_value=[]):
            self.assertEqual(len(t.check_publications(p,'x')),522)
if __name__=='__main__':unittest.main()
