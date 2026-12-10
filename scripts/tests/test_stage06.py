import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import ingest as ing
import expand_corpus as ext
import preview_history as hist


class Stage06Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=ext.load(ext.PILOT)
        cls.manifest=ext.load(ext.MANIFEST)

    def extension(self):
        # Synthetic unit fixtures, never shipped as a reviewed corpus.
        docs=[]
        for d in self.manifest['documents']:
            docs.append({**d,'source_sha256':'a'*64,'retrieved_on':'2026-12-09','warnings':[],
                'provisions':[{'path':'п. 1','text':'Unit test fixture','first_page':d['first_page'],'last_page':d['first_page']}]})
        return {'scope':self.manifest['scope'],'reviewed':True,'review':{'scope':'unit fixture'},'documents':docs}

    def test_exact_pilot_reconstruction(self):
        before=copy.deepcopy(self.base)
        result=hist.build_preview(self.base)
        self.assertEqual(self.base,before)
        self.assertEqual(result,hist.build_preview(self.base))
        self.assertEqual([r['path'] for r in result['changes']],['п. 1.1¹','п. 1.3','п. 1.4'])
        self.assertEqual([r['operation'] for r in result['changes']],['add','append','append'])
        self.assertIsNone(result['changes'][0]['before'])
        self.assertTrue(all(not r['validity_verified'] and r['effective_on_candidate']=='2023-08-11' for r in result['changes']))
        for r in result['changes'][1:]:
            self.assertTrue(r['after'].startswith(r['before']+'\n'))
            self.assertEqual(len(r['sources']),3)
        self.assertIn('цифрового рубля',result['changes'][0]['after'])

    def test_operation_preconditions(self):
        self.assertEqual(hist.apply_operation('a','append','b',ing.digest(b'a')),'a\nb')
        self.assertEqual(hist.apply_operation('a','replace','b',ing.digest(b'a')),'b')
        self.assertIsNone(hist.apply_operation('a','delete','',ing.digest(b'a')))
        with self.assertRaises(ValueError): hist.apply_operation('a','add','b')
        with self.assertRaises(ValueError): hist.apply_operation('a','append','b','wrong')
        with self.assertRaises(ValueError): hist.apply_operation('a','delete','b',ing.digest(b'a'))
        with self.assertRaises(ValueError): hist.quote_payload('other','expected')

    def test_unreviewed_rejected(self):
        extension=self.extension(); extension['reviewed']=False
        with self.assertRaisesRegex(ValueError,'Review'):
            ext.checked_plan(self.base,extension,self.manifest)

    def test_manifest_guard(self):
        extension=self.extension();extension['documents'][0]['published_on']='2026-01-01'
        with self.assertRaisesRegex(ValueError,'manifest mismatch'):
            ext.checked_plan(self.base,extension,self.manifest)

    def test_additive_plan(self):
        extension=self.extension(); before=copy.deepcopy(self.base)
        # Source bytes are not available in the test environment. Mock only
        # validation of the merged files, not the planning or identity logic.
        with patch.object(ing,'verify') as verify:
            statements, rows, baseline=ext.checked_plan(self.base,extension,self.manifest)
        self.assertEqual(len(verify.call_args.args[0]['documents']),4)
        self.assertEqual(self.base,before)
        self.assertEqual(len(baseline),289)
        self.assertEqual(len(rows),2)
        self.assertEqual(len(statements),6)
        self.assertEqual(set(p['number_normalized'] for p in rows),{'6104-У','7079-У'})
        self.assertEqual(sum(q==ing.AMENDS for q,p in statements),2)
        target=ing.act_id(self.base['documents'][0])
        self.assertTrue(all(p['target']==target for q,p in statements if q==ing.AMENDS))
        self.assertTrue(set(p['id'] for p in rows).isdisjoint(p['id'] for p in baseline))

    def test_tampered_pilot_rejected(self):
        data=copy.deepcopy(self.base);data['documents'][1]['source_sha256']='bad'
        with self.assertRaises(ValueError): hist.build_preview(data)

    def test_tampered_amendment_prefix(self):
        data=copy.deepcopy(self.base);data['documents'][1]['provisions'][2]['text']='1.1. Bad operation.'
        with self.assertRaises(ValueError): hist.build_preview(data)


if __name__=='__main__': unittest.main()
