#!/usr/bin/env python3
"""Read-only benchmark against the exact stage 02.2 historical pilot."""
import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import sys
import time
import urllib.error
import urllib.request

import ingest

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / 'data/evaluation/pilot_queries.json'
PILOT = ROOT / 'data/processed/pilot.reviewed.json'
API = os.environ.get('FINLEX_API_URL', 'http://127.0.0.1:8080').rstrip('/')
SEARCH = os.environ.get('FINLEX_SEARCH_URL', 'http://127.0.0.1:9200').rstrip('/')
ML = os.environ.get('FINLEX_ML_URL', 'http://127.0.0.1:8000').rstrip('/')
MODES = {'lexical': 'bm25', 'vector': 'opensearch_knn', 'hybrid': 'rrf', 'hybrid+rerank': 'bge_reranker'}
KS = (1, 3, 5, 10)
LIMIT = max(KS)
WARMUP = 'Как долго действительно платежное поручение для представления в банк?'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def request(url, data=None):
    raw = None if data is None else json.dumps(data, ensure_ascii=False).encode()
    req = urllib.request.Request(url, data=raw, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=160) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f'{url}: HTTP {error.code}: {error.read(4096).decode(errors="replace")}') from error


def expected_corpus(pilot, dataset):
    require(pilot['reviewed'] is True and pilot['scope'] == dataset['scope'], 'Wrong reviewed corpus')
    _, passages = ingest.plan(pilot)
    require(len(passages) == dataset['expected_passages'], 'Unexpected expected passage count')
    expected = {p['id']: p for p in passages}
    require(len(expected) == len(passages), 'Duplicate expected passage IDs')
    return expected


def labels(dataset, pilot, expected):
    provisions = {(d['number'], p['path'], d['source_sha256']): p for d in pilot['documents'] for p in d['provisions']}
    versions = {}
    for p in expected.values():
        key = (p['number_normalized'], p['path'], p['source_sha256'])
        versions.setdefault(key, set()).add(p['provision_version_id'])
    out = {}
    for q in dataset['queries']:
        require(q['id'] not in out and bool(q['query'].strip()) and bool(q['targets']), 'Invalid query entry')
        targets = set()
        for t in q['targets']:
            key = t['number'], t['path'], t['source_sha256']
            require(key in provisions and len(versions.get(key, ())) == 1, 'Unknown or ambiguous target: ' + str(key))
            p = provisions[key]
            require((t['first_page'], t['last_page']) == (p['first_page'], p['last_page']), 'Target source page mismatch')
            targets.update(versions[key])
        require(len(targets) == len(q['targets']), 'Duplicate target')
        out[q['id']] = targets
    require(bool(out), 'Empty evaluation dataset')
    return out


def snapshot(expected):
    # The pilot has fewer than 1,000 passages. Do not silently evaluate an expanded corpus.
    data = request(SEARCH + '/passages-v1/_search?allow_partial_search_results=false', {
        'size': 1000, 'track_total_hits': True, 'query': {'match_all': {}}, 'sort': [{'id': 'asc'}]
    })
    require(data.get('timed_out') is False and data['_shards']['failed'] == 0, 'Incomplete OpenSearch snapshot')
    total = data['hits']['total']
    require(total['relation'] == 'eq' and total['value'] == len(expected), 'Pilot corpus size changed; use a different dataset')
    rows = {}
    for hit in data['hits']['hits']:
        pid, actual = hit['_id'], hit['_source']
        require(pid in expected and pid not in rows, 'Unexpected or duplicate passage: ' + pid)
        wanted = expected[pid]
        require({k:v for k,v in actual.items() if k != 'embedding'} == wanted, 'Indexed text/metadata changed: ' + pid)
        vector = actual.get('embedding')
        require(isinstance(vector, list) and len(vector) == 384 and all(type(x) in (float,int) and math.isfinite(x) for x in vector), 'Invalid embedding: ' + pid)
        rows[pid] = actual
    require(set(rows) == set(expected), 'Missing indexed passages')
    return fingerprint(rows)


def query_search(query, mode, expected):
    started = time.perf_counter()
    data = request(API + '/api/v1/search', {'query': query, 'mode': mode, 'limit': LIMIT})
    wall_ms = (time.perf_counter() - started) * 1000
    require(data['mode'] == mode and data['score_kind'] == MODES[mode], 'Incorrect mode or score type')
    require(data['text_scope'] == 'passage_excerpt', 'Incorrect result scope')
    require(type(data['elapsed_ms']) in (int,float) and math.isfinite(data['elapsed_ms']) and data['elapsed_ms'] >= 0, 'Invalid server elapsed time')
    rows = data['results']
    require(isinstance(rows, list) and len(rows) <= LIMIT, 'Invalid result count')
    ids = set()
    for rank, row in enumerate(rows, 1):
        require(row['rank'] == rank and row['id'] in expected, 'Unexpected rank or passage')
        p = expected[row['id']]
        require(all(row.get(k) == v for k,v in p.items()), 'Result differs from snapshot')
        vid = row['provision_version_id']
        require(vid not in ids, 'Duplicate provision version')
        ids.add(vid)
        require(type(row.get('score')) in (int,float) and math.isfinite(row['score']), 'Invalid score')
    return {'wall_ms': wall_ms, 'response': data}


def metrics(ranked, relevant, ks=KS):
    require(len(ranked) == len(set(ranked)) and bool(relevant), 'Invalid ranked list or labels')
    result = {}
    for k in ks:
        gains = [int(x in relevant) for x in ranked[:k]]
        hit = sum(gains)
        dcg = sum(g / math.log2(i + 2) for i,g in enumerate(gains))
        idcg = sum(1 / math.log2(i + 2) for i in range(min(k,len(relevant))))
        result.update({f'precision@{k}': hit/k, f'recall@{k}': hit/len(relevant),
                       f'mrr@{k}': next((1/(i+1) for i,g in enumerate(gains) if g),0), f'ndcg@{k}': dcg/idcg})
    return result


def nearest_rank(values, percentile):
    return sorted(values)[math.ceil(len(values)*percentile)-1]


def summarize(records):
    result = []
    for mode in MODES:
        rows = [r for r in records if r['mode'] == mode]
        require(bool(rows), 'Missing mode')
        # Same number of repetitions per query: all queries have equal weight.
        wall = [r['wall_ms'] for r in rows]
        server = [r['response']['elapsed_ms'] for r in rows]
        result.append({'mode': mode, 'requests': len(rows), 'queries': len({r['query_id'] for r in rows}),
                       **{k: statistics.mean(r['metrics'][k] for r in rows) for k in rows[0]['metrics']},
                       'server_mean_ms': statistics.mean(server), 'server_p50_ms': statistics.median(server),
                       'server_p95_ms': nearest_rank(server, .95), 'server_max_ms': max(server),
                       'wall_mean_ms': statistics.mean(wall), 'wall_p50_ms': statistics.median(wall),
                       'wall_p95_ms': nearest_rank(wall,.95), 'wall_max_ms': max(wall),
                       'wall_within_2000_fraction': statistics.mean(x <= 2000 for x in wall)})
    return result


def save_json(path, obj):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    temp.replace(path)


def run(args):
    dataset, pilot = (json.loads(p.read_text(encoding='utf-8')) for p in (DATASET, PILOT))
    expected = expected_corpus(pilot, dataset)
    targets = labels(dataset, pilot, expected)
    if args.validate_only:
        print(f'Validated {len(targets)} queries, {sum(map(len,targets.values()))} target labels, {len(expected)} passages. No service calls.')
        return
    health = request(API + '/healthz')
    require(health.get('stage') == 'navigation', 'Expected stage 04 navigation backend')
    print('Verifying exact indexed corpus...', flush=True)
    start_hash = snapshot(expected)
    run_dir = ROOT / 'data/evaluation/runs' / dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    run_dir.mkdir(parents=True, exist_ok=False)
    report = {'status':'running', 'dataset_id':dataset['dataset_id'], 'dataset_sha256':fingerprint(dataset),
              'pilot_sha256':fingerprint(pilot), 'index_sha256':start_hash, 'passages':len(expected),
              'annotation':dataset['annotation'], 'repeats':args.repeats, 'seed':args.seed, 'limit':LIMIT, 'ks':KS,
              'warmup_query':WARMUP, 'started_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
              'backend_health':health, 'ml_health_before':None, 'warmups':[], 'targets':{k:sorted(v) for k,v in targets.items()},
              'dataset':dataset, 'records':[]}
    report_path = run_dir / 'run.json'
    save_json(report_path, report)
    try:
        report['ml_health_before'] = request(ML+'/healthz')
        require(report['ml_health_before']['embedding_model'] == 'intfloat/multilingual-e5-small' and report['ml_health_before']['rerank_model'] == 'BAAI/bge-reranker-v2-m3', 'Unexpected ML model configuration')
        for mode in MODES:
            print('Warm-up:', mode, flush=True)
            report['warmups'].append({'mode':mode, **query_search(WARMUP,mode,expected)})
        rng = random.Random(args.seed)
        total = len(dataset['queries'])*len(MODES)*args.repeats
        for repetition in range(1,args.repeats+1):
            jobs = [(q,mode) for q in dataset['queries'] for mode in MODES]
            rng.shuffle(jobs)
            for q,mode in jobs:
                sample = query_search(q['query'],mode,expected)
                ranked = [r['provision_version_id'] for r in sample['response']['results']]
                record = {'query_id':q['id'],'query':q['query'],'category':q['category'],'mode':mode,'repetition':repetition,
                          **sample,'metrics':metrics(ranked,targets[q['id']])}
                report['records'].append(record)
                save_json(report_path,report)
                print(f'{len(report["records"])}/{total} {q["id"]} {mode}: {sample["wall_ms"]:.1f} ms; recall@10={record["metrics"]["recall@10"]:.2f}', flush=True)
        require(snapshot(expected) == start_hash, 'Index changed during evaluation')
        report['ml_health_after'] = request(ML+'/healthz')
        summary = summarize(report['records'])
        report['summary'] = summary
        with (run_dir/'summary.csv').open('w',encoding='utf-8',newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(summary[0])); w.writeheader(); w.writerows(summary)
        report['status'] = 'complete'
        report['finished_utc'] = dt.datetime.now(dt.timezone.utc).isoformat()
        save_json(report_path,report)
        print('\nMode                 P@5   R@5   MRR@10 nDCG@10  wall P50/P95 (ms)')
        for r in summary:
            print(f'{r["mode"]:20} {r["precision@5"]:.3f} {r["recall@5"]:.3f} {r["mrr@10"]:.3f}  {r["ndcg@10"]:.3f}   {r["wall_p50_ms"]:.1f}/{r["wall_p95_ms"]:.1f}')
        print('Results:',run_dir)
    except (Exception, KeyboardInterrupt) as exc:
        report['status'] = 'incomplete'; report['error'] = str(exc) or type(exc).__name__
        report.pop('summary',None)
        (run_dir/'summary.csv').unlink(missing_ok=True)
        save_json(report_path,report)
        print('Incomplete run:',report_path,file=sys.stderr)
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repeats',type=int,default=1,choices=range(1,11))
    p.add_argument('--seed',type=int,default=762)
    p.add_argument('--validate-only',action='store_true')
    try:
        run(p.parse_args())
    except (Exception,KeyboardInterrupt) as exc:
        print('FAIL:',str(exc) or type(exc).__name__,file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
