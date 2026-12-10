#!/usr/bin/env python3
"""Read-only benchmark of stage 09 publications and reviewed historical search."""
import argparse
import csv
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import random
import sys
import time

import publish_thematic as thematic
import publish_history as hist

SPEC = importlib.util.spec_from_file_location('pilot_eval', Path(__file__).with_name('evaluate-search.py'))
ev = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ev)
ROOT = ev.ROOT
DATASET = ROOT / 'data/evaluation/final_queries.json'
PILOT_REF = ROOT / 'data/evaluation/pilot_reference.json'
INDEX = {'publication': 'passages-v1', 'history': hist.ALIAS}
COHORTS = ('pilot_replay', 'thematic', 'history')
require = ev.require


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def unique(rows):
    out = {r['id']: r for r in rows}
    require(len(out) == len(rows), 'Duplicate passage IDs')
    return out


def prepare():
    dataset, pilot_dataset, reference = (load_json(p) for p in (DATASET, ev.DATASET, PILOT_REF))
    base, exp, plan = thematic.load_plan()
    expected = {'publication': unique(plan['old'] + plan['new']), 'history': unique(plan['history'][2])}
    require(dataset['dataset_id'] == 'expanded-publications-history-v1', 'Unknown dataset')
    require(len(expected['publication']) == dataset['expected_publications'] == 522, 'Wrong publication corpus')
    require(len(expected['history']) == dataset['expected_history'] == 302, 'Wrong historical corpus')
    require(not set(expected['publication']) & set(expected['history']), 'Index identity collision')
    require(all(not r['validity_verified'] for r in expected['publication'].values()), 'Unexpected publication intervals')
    require(all(r['validity_verified'] for r in expected['history'].values()), 'Unverified historical interval')
    baseline = ev.expected_corpus(base, pilot_dataset)
    require(all(expected['publication'].get(k) == v for k,v in baseline.items()), 'Pilot corpus was changed')
    require(reference['dataset_sha256'] == ev.fingerprint(pilot_dataset), 'Pilot query dataset has changed')
    pilot_labels = ev.labels(pilot_dataset, base, baseline)
    all_docs = {'documents': base['documents'] + exp['documents'] + list(plan['docs'].values())}
    new_labels = ev.labels({'queries': dataset['new_queries']}, all_docs, expected['publication'])
    queries = []
    for cohort, qset, labels in [('pilot_replay', pilot_dataset['queries'], pilot_labels), ('thematic', dataset['new_queries'], new_labels)]:
        for q in qset:
            require(not q.get('as_of'), 'Date in publication query')
            queries.append({**q, 'cohort': cohort, 'relevant_ids': sorted(labels[q['id']])})
    records = {r['id']: r for r in plan['history'][1]}
    pairs = {}
    for q in dataset['history_queries']:
        day = q['as_of']
        require(hist.START <= day < hist.END and dt.date.fromisoformat(day).isoformat() == day, 'Invalid date')
        require(bool(q['query'].strip()) and len(q['targets']) == 1, 'Invalid history query')
        target = q['targets'][0]
        active = [r for r in records.values() if r['path'] == target['path'] and r['valid_from'] <= day < r['valid_to']]
        require(len(active) == 1 and target['number'] == '762-П', 'Ambiguous or missing history target')
        r = active[0]
        require(target['version_id'] == r['id'] and target['text_sha256'] == hashlib.sha256(r['text'].encode()).hexdigest()
                and (target['valid_from'],target['valid_to']) == (r['valid_from'],r['valid_to'])
                and target['sources'] == json.loads(r['sources_json']), 'History judgment no longer matches source')
        require(any(p['provision_version_id'] == r['id'] for p in expected['history'].values()), 'Missing indexed history version')
        queries.append({**q, 'cohort': 'history', 'relevant_ids': [r['id']]})
        pairs.setdefault(q['pair_id'], []).append(q)
    require(len(pairs) == 6, 'Wrong pair count')
    for key, items in pairs.items():
        require(len(items) == 2, 'Incomplete date pair')
        a,b = sorted(items, key=lambda x:x['as_of'])
        require(a['query'] == b['query'] and a['category'] == b['category'] and a['targets'][0]['path'] == b['targets'][0]['path'], 'Date pair mismatch')
        require((dt.date.fromisoformat(b['as_of'])-dt.date.fromisoformat(a['as_of'])).days == 1, 'Non-adjacent dates')
        same = a['targets'][0]['version_id'] == b['targets'][0]['version_id']
        require(same == (a['category'] == 'unchanged_control'), 'Incorrect transition label')
    require(len({q['id'] for q in queries}) == len(queries) == 60, 'Wrong query count or duplicate query ID')
    require([sum(q['cohort']==c for q in queries) for c in COHORTS] == [24,24,12], 'Wrong cohort counts')
    return dataset, pilot_dataset, reference, expected, baseline, queries


def snapshot(index, expected):
    rows = {}
    for hit in hist.all_hits(index):
        pid, actual = hit['_id'], hit['_source']
        require(pid in expected and pid not in rows, 'Unexpected/duplicate index ID: '+pid)
        require({k:v for k,v in actual.items() if k != 'embedding'} == expected[pid], 'Indexed source changed: '+pid)
        vec = actual.get('embedding')
        require(isinstance(vec,list) and len(vec)==384 and all(type(x) in (float,int) and math.isfinite(x) for x in vec)
                and math.isfinite(sum(x*x for x in vec)) and any(x!=0 for x in vec), 'Invalid embedding: '+pid)
        rows[pid] = actual
    require(set(rows)==set(expected), 'Missing index rows: '+index)
    return rows


def snapshot_all(expected, baseline):
    rows = {kind:snapshot(INDEX[kind], expected[kind]) for kind in INDEX}
    return {**{kind:ev.fingerprint(r) for kind,r in rows.items()},
            'pilot_subset':ev.fingerprint({k:rows['publication'][k] for k in baseline})}


def validate_response(data, query, mode, expected):
    day = query.get('as_of')
    require(data['mode']==mode and data['score_kind']==ev.MODES[mode] and data['text_scope']=='passage_excerpt', 'Wrong search mode or scope')
    require((data.get('as_of') or None)==day, 'Wrong response date')
    elapsed = data['elapsed_ms']
    require(type(elapsed) in (int,float) and math.isfinite(elapsed) and elapsed>=0, 'Invalid elapsed time')
    rows = data['results']
    require(isinstance(rows,list) and len(rows)<=ev.LIMIT, 'Invalid result count')
    versions, provisions = set(),set()
    for rank,row in enumerate(rows,1):
        require(row['rank']==rank and row['id'] in expected, 'Unexpected result ID or rank')
        p = expected[row['id']]
        require(all(row.get(k)==v for k,v in p.items()), 'Response payload differs from verified index')
        require(type(row.get('score')) in (int,float) and math.isfinite(row['score']), 'Invalid score')
        vid = row['provision_version_id']; pid = row['provision_id']
        require(vid not in versions, 'Duplicate version in response')
        if day:
            require(p['number_normalized']=='762-П' and p['validity_verified'] is True and p['valid_from']<=day<p['valid_to'], 'Historical interval violation')
            require(pid not in provisions, 'More than one version of a provision on date')
        else:
            require(p['validity_verified'] is False, 'Historical version leaked into publication search')
        versions.add(vid); provisions.add(pid)
    return [r['provision_version_id'] for r in rows]


def execute(query, mode, expected):
    payload = {'query':query['query'], 'mode':mode, 'limit':ev.LIMIT}
    if query.get('as_of'): payload['as_of']=query['as_of']
    index = 'history' if query.get('as_of') else 'publication'
    started=time.perf_counter()
    data=ev.request(ev.API+'/api/v1/search', payload)
    elapsed=(time.perf_counter()-started)*1000
    ranked=validate_response(data,query,mode,expected[index])
    return {'request':payload, 'wall_ms':elapsed, 'response':data, 'ranked_ids':ranked}


def summaries(records):
    groups={c:[r for r in records if r['cohort']==c] for c in COHORTS}
    groups['publication_all']=groups['pilot_replay']+groups['thematic']
    # Never average the publication and history tasks together.
    return [{'cohort':c,**r} for c,rows in groups.items() for r in ev.summarize(rows)]


def pair_results(queries, records):
    pairs={}
    for q in queries:
        if q.get('pair_id'): pairs.setdefault(q['pair_id'],[]).append(q)
    by_key={(r['query_id'],r['mode'],r['repetition']):r for r in records}
    out=[]
    for key,items in sorted(pairs.items()):
        a,b=sorted(items,key=lambda q:q['as_of'])
        for mode in ev.MODES:
            for rep in sorted({r['repetition'] for r in records}):
                x,y=by_key[(a['id'],mode,rep)],by_key[(b['id'],mode,rep)]
                ra,rb=(next((i for i,v in enumerate(r['ranked_ids'],1) if v==q['relevant_ids'][0]),None) for q,r in [(a,x),(b,y)])
                out.append({'pair_id':key,'mode':mode,'repetition':rep,'path':a['targets'][0]['path'],'category':a['category'],
                            'date_before':a['as_of'],'date_after':b['as_of'],'rank_before':ra,'rank_after':rb,
                            'both_top1':int(ra==rb==1),'both_top5':int(ra is not None and rb is not None and max(ra,rb)<=5),
                            'both_top10':int(ra is not None and rb is not None),'target_version_before':a['relevant_ids'][0],'target_version_after':b['relevant_ids'][0]})
    return out


def csv_write(path, rows):
    require(bool(rows),'Empty CSV')
    temp=path.with_suffix('.tmp')
    with temp.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    temp.replace(path)


def run(args):
    dataset,pilot,reference,expected,baseline,queries=prepare()
    print(f'Validated {len(queries)} query cases (24 pilot + 24 thematic + 12 history), {sum(len(q["relevant_ids"]) for q in queries)} target assignments, 522 + 302 passages.',flush=True)
    if args.validate_only:
        print('No service calls.');return
    health=ev.request(ev.API+'/healthz')
    require(health.get('stage')=='thematic','Expected stage 09 backend')
    print('Verifying both search indexes...',flush=True)
    initial=snapshot_all(expected,baseline)
    same=initial['pilot_subset']==reference['index_sha256']
    print('Pilot embedding and payload fingerprint matches original run:',same,flush=True)
    run_dir=ROOT/'data/evaluation/final-runs'/dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    run_dir.mkdir(parents=True,exist_ok=False)
    report={'status':'running','dataset_id':dataset['dataset_id'],'dataset_sha256':ev.fingerprint(dataset),'pilot_dataset_sha256':ev.fingerprint(pilot),
            'annotation':dataset['annotation'],'scope':'publication and historical search evaluated separately','indexes':INDEX,'passages':{k:len(v) for k,v in expected.items()},
            'initial_fingerprints':initial,'pilot_reference':reference,'pilot_fingerprint_matches':same,'repeats':args.repeats,'seed':args.seed,'limit':ev.LIMIT,'ks':ev.KS,
            'started_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'host':{'system':platform.system(),'machine':platform.machine(),'kernel':platform.release(),'logical_cpus':os.cpu_count()},
            'backend_health':health,'queries':queries,'warmups':[],'records':[]}
    path=run_dir/'run.json';ev.save_json(path,report)
    try:
        report['ml_health_before']=ev.request(ev.ML+'/healthz')
        require(report['ml_health_before']['embedding_model']=='intfloat/multilingual-e5-small' and report['ml_health_before']['rerank_model']=='BAAI/bge-reranker-v2-m3','Unexpected ML models')
        for query in [{'query':ev.WARMUP},{'query':ev.WARMUP,'as_of':'2026-04-01'}]:
            for mode in ev.MODES:
                print('Warm-up:',query.get('as_of','publication'),mode,flush=True)
                report['warmups'].append(execute(query,mode,expected))
        rng=random.Random(args.seed);total=len(queries)*len(ev.MODES)*args.repeats
        for repetition in range(1,args.repeats+1):
            jobs=[(q,m) for q in queries for m in ev.MODES];rng.shuffle(jobs)
            for q,mode in jobs:
                sample=execute(q,mode,expected)
                record={'query_id':q['id'],'query':q['query'],'cohort':q['cohort'],'category':q['category'],'as_of':q.get('as_of'),'mode':mode,'repetition':repetition,
                        **sample,'metrics':ev.metrics(sample['ranked_ids'],set(q['relevant_ids']))}
                report['records'].append(record)
                # Preserve raw responses, including on an interrupted experiment.
                ev.save_json(path,report)
                print(f'{len(report["records"])}/{total} {q["id"]} {mode}: {sample["wall_ms"]:.1f} ms; R@10={record["metrics"]["recall@10"]:.2f}',flush=True)
        require(len(report['records'])==total,'Incomplete run')
        report['final_fingerprints']=snapshot_all(expected,baseline)
        require(report['final_fingerprints']==initial,'Index changed during evaluation')
        report['ml_health_after']=ev.request(ev.ML+'/healthz')
        summary=summaries(report['records']);pairs=pair_results(queries,report['records'])
        per_query=[{k:r[k] for k in ('query_id','query','cohort','category','as_of','mode','repetition','wall_ms')} | {'server_ms':r['response']['elapsed_ms']} | r['metrics'] for r in report['records']]
        csv_write(run_dir/'summary.csv',summary);csv_write(run_dir/'per-query.csv',per_query);csv_write(run_dir/'historical-pairs.csv',pairs)
        report['summary']=summary;report['historical_pairs']=pairs;report['status']='complete';report['finished_utc']=dt.datetime.now(dt.timezone.utc).isoformat();ev.save_json(path,report)
        print('\nCohort / Mode                      P@5   R@5   MRR@10 nDCG@10 wall P50/P95 (ms)')
        for r in summary:
            print(f'{r["cohort"]:16} {r["mode"]:16} {r["precision@5"]:.3f} {r["recall@5"]:.3f} {r["mrr@10"]:.3f} {r["ndcg@10"]:.3f}  {r["wall_p50_ms"]:.1f}/{r["wall_p95_ms"]:.1f}')
        print('Results:',run_dir)
    except (Exception,KeyboardInterrupt) as exc:
        report['status']='incomplete';report['error']=str(exc) or type(exc).__name__
        for name in ('summary.csv','per-query.csv','historical-pairs.csv'):(run_dir/name).unlink(missing_ok=True)
        for key in ('summary','historical_pairs'):report.pop(key,None)
        ev.save_json(path,report);print('Incomplete run:',path,file=sys.stderr);raise


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--validate-only',action='store_true');p.add_argument('--repeats',type=int,choices=range(1,11),default=1);p.add_argument('--seed',type=int,default=762)
    try:run(p.parse_args())
    except (Exception,KeyboardInterrupt) as exc:print('FAIL:',str(exc) or type(exc).__name__,file=sys.stderr);return 1
    return 0

if __name__=='__main__':sys.exit(main())
