import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPTS=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SCRIPTS))
spec=importlib.util.spec_from_file_location('evaluate_final',SCRIPTS/'evaluate-final.py')
ev=importlib.util.module_from_spec(spec);spec.loader.exec_module(ev)


class Stage10Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prepared=ev.prepare()
        _,_,_,cls.expected,cls.baseline,cls.queries=cls.prepared

    def test_dataset_counts_and_scope(self):
        self.assertEqual(len(self.queries),60)
        self.assertEqual(sum(len(q['relevant_ids']) for q in self.queries),63)
        self.assertEqual(len(self.expected['publication']),522)
        self.assertEqual(len(self.expected['history']),302)
        self.assertEqual(len(self.baseline),289)
        self.assertEqual([sum(q['cohort']==c for q in self.queries) for c in ev.COHORTS],[24,24,12])
        self.assertEqual(len({t['number'] for q in self.queries if not q.get('as_of') for t in q['targets']}),7)

    def test_snapshot_validates_ids_text_vectors(self):
        p=next(iter(self.baseline.values())); hit={'_id':p['id'],'_source':{**p,'embedding':[.1]*384}}
        with patch.object(ev.hist,'all_hits',return_value=[hit]):
            self.assertEqual(ev.snapshot('test',{p['id']:p}),{p['id']:hit['_source']})
            hit['_source']['text']='changed'
            with self.assertRaisesRegex(ValueError,'source changed'):ev.snapshot('test',{p['id']:p})
            hit['_source']['text']=p['text'];hit['_source']['embedding']=[0]*384
            with self.assertRaisesRegex(ValueError,'Invalid embedding'):ev.snapshot('test',{p['id']:p})
            hit['_source']['embedding']=[.1]*384
            with self.assertRaisesRegex(ValueError,'Unexpected/duplicate'):ev.snapshot('test',{})
        with patch.object(ev.hist,'all_hits',return_value=[hit,hit]):
            with self.assertRaisesRegex(ValueError,'Unexpected/duplicate'):ev.snapshot('test',{p['id']:p})
        with patch.object(ev.hist,'all_hits',return_value=[]):
            with self.assertRaisesRegex(ValueError,'Missing index'):ev.snapshot('test',{p['id']:p})

    def make_response(self,q,mode,vid=None):
        kind='history' if q.get('as_of') else 'publication'
        vid=vid or q['relevant_ids'][0]
        row=next(p for p in self.expected[kind].values() if p['provision_version_id']==vid)
        return {'mode':mode,'score_kind':ev.ev.MODES[mode],'text_scope':'passage_excerpt','elapsed_ms':12,
                'results':[{'rank':1,'score':.1,**row}],**({'as_of':q['as_of']} if q.get('as_of') else {})}

    def test_response_rejects_wrong_date_version_and_duplicate(self):
        a,b=[q for q in self.queries if q.get('pair_id')=='H01']
        data=self.make_response(b,'hybrid')
        self.assertEqual(ev.validate_response(data,b,'hybrid',self.expected['history']),b['relevant_ids'])
        stale=self.make_response(b,'hybrid',a['relevant_ids'][0])
        with self.assertRaisesRegex(ValueError,'interval violation'):ev.validate_response(stale,b,'hybrid',self.expected['history'])
        with self.assertRaisesRegex(ValueError,'Wrong response date'):ev.validate_response(data,a,'hybrid',self.expected['history'])
        data['results'].append({**data['results'][0],'rank':2})
        with self.assertRaisesRegex(ValueError,'Duplicate version'):ev.validate_response(data,b,'hybrid',self.expected['history'])

    def test_labels_reject_tampered_history_source(self):
        original=ev.load_json
        def load(p):
            d=original(p)
            if p==ev.DATASET:
                d['history_queries'][0]['targets'][0]['text_sha256']='bad'
            return d
        with patch.object(ev,'load_json',side_effect=load):
            with self.assertRaisesRegex(ValueError,'History judgment'):ev.prepare()

    def test_mocked_full_run_and_cohort_summary(self):
        # Synthetic service replies verify orchestration, not retrieval quality.
        lookup={(q['query'],q.get('as_of')):q for q in self.queries}
        hashes={'publication':'pub','history':'hist','pilot_subset':self.prepared[2]['index_sha256']}
        def request(url,payload=None):
            if url.endswith('/healthz'):
                return {'stage':'thematic','embedding_model':'intfloat/multilingual-e5-small','rerank_model':'BAAI/bge-reranker-v2-m3'}
            q=lookup.get((payload['query'],payload.get('as_of')))
            if q is None:
                q=next(q for q in self.queries if q.get('as_of')==payload.get('as_of'))
            return self.make_response(q,payload['mode'])
        with tempfile.TemporaryDirectory() as tmp, patch.object(ev,'ROOT',Path(tmp)),patch.object(ev,'prepare',return_value=self.prepared),patch.object(ev,'snapshot_all',return_value=hashes),patch.object(ev.ev,'request',side_effect=request),contextlib.redirect_stdout(io.StringIO()):
            ev.run(SimpleNamespace(validate_only=False,repeats=1,seed=762))
            folder,=list((Path(tmp)/'data/evaluation/final-runs').iterdir())
            report=json.loads((folder/'run.json').read_text())
            self.assertEqual(report['status'],'complete')
            self.assertEqual(len(report['records']),240)
            self.assertEqual(len(report['warmups']),8)
            self.assertEqual(len(report['summary']),16)
            self.assertEqual(len(report['historical_pairs']),24)
            self.assertTrue(all(r['both_top1']==1 for r in report['historical_pairs']))
            self.assertEqual({r['cohort']:r['queries'] for r in report['summary']},{'pilot_replay':24,'thematic':24,'history':12,'publication_all':48})
            self.assertTrue(all((folder/f).is_file() for f in ('summary.csv','per-query.csv','historical-pairs.csv')))

    def test_incomplete_run_does_not_publish_summary(self):
        hashes={'publication':'pub','history':'hist','pilot_subset':self.prepared[2]['index_sha256']}
        with tempfile.TemporaryDirectory() as tmp,patch.object(ev,'ROOT',Path(tmp)),patch.object(ev,'prepare',return_value=self.prepared),patch.object(ev,'snapshot_all',return_value=hashes),patch.object(ev.ev,'request',side_effect=[{'stage':'thematic'},RuntimeError('test failure')]),contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError,'test failure'):ev.run(SimpleNamespace(validate_only=False,repeats=1,seed=762))
            folder,=list((Path(tmp)/'data/evaluation/final-runs').iterdir())
            self.assertEqual(json.loads((folder/'run.json').read_text())['status'],'incomplete')
            self.assertFalse((folder/'summary.csv').exists())

if __name__=='__main__':unittest.main()
