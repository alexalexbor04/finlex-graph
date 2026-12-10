import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SCRIPTS))
spec = importlib.util.spec_from_file_location('evaluate_search', SCRIPTS/'evaluate-search.py')
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


class EvaluationTests(unittest.TestCase):
    def test_metrics_first(self):
        m=ev.metrics(['a','b','c'],{'a'},(1,3,5))
        self.assertEqual(m['precision@1'],1)
        self.assertEqual(m['precision@5'],.2)
        self.assertEqual(m['recall@5'],1)
        self.assertEqual(m['mrr@5'],1)
        self.assertEqual(m['ndcg@5'],1)

    def test_metrics_two_targets(self):
        m=ev.metrics(['z','a','b'],{'a','b'},(1,2,3))
        self.assertEqual(m['recall@1'],0)
        self.assertEqual(m['recall@2'],.5)
        self.assertEqual(m['mrr@3'],.5)
        self.assertEqual(m['recall@3'],1)
        self.assertAlmostEqual(m['ndcg@3'],(1/ev.math.log2(3)+.5)/(1+1/ev.math.log2(3)))

    def test_empty_ranking(self):
        self.assertTrue(all(x==0 for x in ev.metrics([],{'a'}).values()))

    def test_duplicate_ranking(self):
        with self.assertRaises(ValueError):
            ev.metrics(['a','a'],{'a'})

    def test_p95(self):
        self.assertEqual(ev.nearest_rank(list(range(1,25)),.95),23)

    def test_dataset_alignment(self):
        d,p=(json.loads(f.read_text(encoding='utf-8')) for f in (ev.DATASET,ev.PILOT))
        corpus=ev.expected_corpus(p,d)
        labels=ev.labels(d,p,corpus)
        self.assertEqual(len(labels),24)
        self.assertEqual(sum(map(len,labels.values())),27)
        self.assertEqual(len(corpus),289)

    def test_snapshot_rejects_mutation(self):
        p={'id':'a','text':'source'}
        data={'timed_out':False,'_shards':{'failed':0},'hits':{'total':{'relation':'eq','value':1},'hits':[{'_id':'a','_source':{**p,'embedding':[0.1]*384}}]}}
        with patch.object(ev,'request',return_value=data):
            self.assertEqual(len(ev.snapshot({'a':p})),64)
            data['hits']['hits'][0]['_source']['text']='mutated'
            with self.assertRaises(ValueError):
                ev.snapshot({'a':p})

    def test_query_contract(self):
        p={'id':'a','provision_version_id':'v','text':'test'}
        response={'mode':'hybrid','score_kind':'rrf','text_scope':'passage_excerpt','elapsed_ms':12,'results':[{'rank':1,'score':.1,**p}]}
        with patch.object(ev,'request',return_value=response):
            self.assertEqual(ev.query_search('q','hybrid',{'a':p})['response'],response)
            response['results'].append({'rank':2,'score':.1,**p})
            with self.assertRaises(ValueError):
                ev.query_search('q','hybrid',{'a':p})

if __name__ == '__main__':
    unittest.main()
