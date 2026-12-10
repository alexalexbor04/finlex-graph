import copy
import sys
from pathlib import Path
import unittest
from collections import Counter
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import publish_relations as r
import expand_corpus as ext
import prepare_thematic as theme

class Stage08Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base,cls.exp,cls.manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
        cls.review=ext.load(r.MANIFEST)
        cls.plan=r.build(cls.base,cls.exp,cls.manifest,cls.review)

    def build(self,review):return r.build(self.base,self.exp,self.manifest,review)

    def test_counts_and_stable_ids(self):
        nodes,edges,_,history=self.plan
        self.assertEqual(Counter(label for label,_ in nodes.values()),{'ReferencedAct':19,'Term':5})
        self.assertEqual(Counter(x['type'] for x in edges),{'IMPLEMENTS':17,'REPEALS':8,'CITES':6,'DEFINES':5})
        self.assertEqual(len(history[2]),302);self.assertEqual(len(history[4])+len(history[5]),329)
        self.assertEqual(self.plan,self.build(self.review))

    def test_all_edges_bound_to_verified_publication(self):
        nodes,edges,sources,_=self.plan
        for e in edges:
            p=e['props'];source=sources[p['source_version_id']]
            self.assertIn(p['evidence'],source[3]);self.assertEqual(p['source_sha256'],source[4]);self.assertEqual(e['source'],source[0] if e['type']=='DEFINES' else source[1]);self.assertEqual(nodes[e['target']][0],'Term' if e['type']=='DEFINES' else 'ReferencedAct')

    def test_reject_tampered_evidence_and_unreviewed(self):
        for key,value in [('evidence','Unrelated text not in source'),('source_text_sha256','0'*64),('type','UNVERIFIED'),('target','unknown')]:
            bad=copy.deepcopy(self.review);bad['relations'][0][key]=value
            with self.assertRaises((ValueError,KeyError)):self.build(bad)
        bad=copy.deepcopy(self.review);bad['reviewed']=False
        with self.assertRaisesRegex(ValueError,'Unreviewed'):self.build(bad)

    def test_duplicate_edge(self):
        bad=copy.deepcopy(self.review);bad['relations'].append(bad['relations'][0])
        with self.assertRaisesRegex(ValueError,'Duplicate reviewed edge'):self.build(bad)

    def test_graph_statements_only_new_relations(self):
        plan=r.graph_plan(self.plan)
        self.assertEqual(len(plan),60)
        self.assertTrue(all('DELETE' not in q and 'ON CREATE SET' in q for q,_ in plan))
        self.assertEqual(sum('MERGE (s)-[r:DEFINES' in q for q,_ in plan),5)

    def test_verify_exact_and_partial(self):
        nodes,rows,_,_=self.plan
        expected=list(r.expected_edges(rows).values());stored=[[i,[label],props] for i,(label,props) in nodes.items()]
        with patch.object(r,'read_rows',side_effect=[expected,stored]):r.verify(self.plan,'x')
        with patch.object(r,'read_rows',side_effect=[expected[:-1],stored]):
            with self.assertRaisesRegex(ValueError,'Incomplete'):r.verify(self.plan,'x')
        with patch.object(r,'read_rows',side_effect=[expected[:-1],stored]):r.verify(self.plan,'x',partial=True)
        bad=copy.deepcopy(expected);bad[0][3]['verified']=False
        with patch.object(r,'read_rows',return_value=bad):
            with self.assertRaisesRegex(ValueError,'Conflicting'):r.verify(self.plan,'x')

    def test_thematic_sources_and_unreviewed_extraction(self):
        m=ext.load(theme.MANIFEST);self.assertFalse(m['reviewed']);self.assertEqual(len(m['documents']),3)
        d=m['documents'][0]
        with patch.object(theme.subprocess,'check_output',side_effect=['№ 5286-У\n1. '+('Текст нормы. '*20),'2. Конец.']):
            pages,provisions,warnings=theme.extract(d,Path('sample.pdf'))
        self.assertEqual([x['page'] for x in pages],[37,38]);self.assertEqual(len(provisions),3)
        self.assertEqual(warnings,[])

if __name__=='__main__':unittest.main()
