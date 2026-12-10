#!/usr/bin/env python3
"""Offline audit of a completed Stage 10 run. Never calls services or changes data."""
import argparse
import csv
import itertools
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

MODES = ('lexical', 'vector', 'hybrid', 'hybrid+rerank')
COHORTS = ('pilot_replay', 'thematic', 'history')
KS = (1, 3, 5, 10)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def same(a, b):
    if a is None:
        return b is None or b == ''
    if isinstance(a, (int, float)):
        return math.isclose(a, float(b), rel_tol=1e-10, abs_tol=1e-9)
    return a == b


def check_rows(actual, expected, label):
    require(len(actual) == len(expected), label + ': row count')
    for i, (a, b) in enumerate(zip(actual, expected), 1):
        require(set(a) == set(b) and all(same(v, b[k]) for k, v in a.items()),
                f'{label}: mismatch at row {i}')


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def metrics(ids, relevant):
    out = {}
    for k in KS:
        hits = [int(i in relevant) for i in ids[:k]]
        ideal = sum(1 / math.log2(j + 2) for j in range(min(k, len(relevant))))
        out.update({f'precision@{k}': sum(hits) / k,
                    f'recall@{k}': sum(hits) / len(relevant),
                    f'mrr@{k}': next((1 / (j + 1) for j, v in enumerate(hits) if v), 0),
                    f'ndcg@{k}': sum(v / math.log2(j + 2) for j, v in enumerate(hits)) / ideal})
    return out


def audit(run_dir):
    r = json.loads((run_dir / 'run.json').read_text(encoding='utf-8'))
    require(r['status'] == 'complete' and r['dataset_id'] == 'expanded-publications-history-v1', 'Incomplete/wrong run')
    require(r['passages'] == {'publication': 522, 'history': 302} and r['limit'] == 10 and tuple(r['ks']) == KS, 'Wrong scope')
    require(r['initial_fingerprints'] == r['final_fingerprints'], 'Recorded index fingerprints differ')
    require(r['pilot_fingerprint_matches'] and r['initial_fingerprints']['pilot_subset'] == r['pilot_reference']['index_sha256'], 'Pilot fingerprint differs')
    q = {x['id']: x for x in r['queries']}
    require(len(q) == len(r['queries']) == 60 and Counter(x['cohort'] for x in q.values()) == dict(zip(COHORTS, (24, 24, 12))), 'Wrong query set')
    require(sum(len(x['relevant_ids']) for x in q.values()) == 63, 'Wrong target count')
    reps = r['repeats']
    require(type(reps) is int and reps >= 1, 'Invalid repetition count')
    expected_keys = set(itertools.product(q, MODES, range(1, reps + 1)))
    groups, keys, per = defaultdict(list), {}, []
    for x in r['records']:
        key = (x['query_id'], x['mode'], x['repetition'])
        require(key in expected_keys and key not in keys, f'Duplicate/invalid request: {key}')
        query = q[key[0]]
        day = query.get('as_of')
        require(x['query'] == query['query'] and x['cohort'] == query['cohort'] and x['category'] == query['category'] and (x.get('as_of') or None) == day, f'Query mismatch: {key}')
        require(x['request']['query'] == query['query'] and x['request']['mode'] == key[1] and x['request']['limit'] == 10 and x['request'].get('as_of') == day, f'Request mismatch: {key}')
        out = x['response']; hits = out['results']; ids = [h['provision_version_id'] for h in hits]
        require(out['mode'] == key[1] and (out.get('as_of') or None) == day and out['text_scope'] == 'passage_excerpt', f'Response mismatch: {key}')
        require(ids == x['ranked_ids'] and len(ids) == len(set(ids)) <= 10, f'Invalid result list: {key}')
        require([h['rank'] for h in hits] == list(range(1, len(ids) + 1)), f'Invalid rank order: {key}')
        if day:
            require(len({h['provision_id'] for h in hits}) == len(hits), f'Duplicate historical provision: {key}')
            require(all(h['validity_verified'] is True and h['valid_from'] <= day < h['valid_to'] for h in hits), f'Invalid historical interval: {key}')
        else:
            require(all(h['validity_verified'] is False for h in hits), f'History leaked into publication search: {key}')
        require(all(math.isfinite(v) and v >= 0 for v in (x['wall_ms'], out['elapsed_ms'])), f'Invalid timings: {key}')
        calc = metrics(ids, set(query['relevant_ids']))
        check_rows([calc], [x['metrics']], f'Metrics {key}')
        row = {k: x[k] for k in ('query_id', 'query', 'cohort', 'category', 'as_of', 'mode', 'repetition', 'wall_ms')}
        row.update(server_ms=out['elapsed_ms'], **calc)
        per.append(row); keys[key] = x; groups[key[:2]].append(x)
    require(set(keys) == expected_keys, 'Incomplete request matrix')
    check_rows(per, csv_rows(run_dir / 'per-query.csv'), 'per-query.csv')
    summaries = []
    for cohort, mode in itertools.product((*COHORTS, 'publication_all'), MODES):
        xs = [x for x in per if x['mode'] == mode and (x['cohort'] == cohort or cohort == 'publication_all' and x['cohort'] != 'history')]
        s = dict(cohort=cohort, mode=mode, requests=len(xs), queries=len({x['query_id'] for x in xs}))
        s.update({k: statistics.mean(x[k] for x in xs) for k in metrics([], {'target'})})
        for prefix in ('server', 'wall'):
            times = sorted(x[prefix + '_ms'] for x in xs)
            s.update({prefix+'_mean_ms': statistics.mean(times), prefix+'_p50_ms': statistics.median(times), prefix+'_p95_ms': times[math.ceil(.95 * len(times))-1], prefix+'_max_ms': times[-1]})
        s['wall_within_2000_fraction'] = sum(x['wall_ms'] <= 2000 for x in xs) / len(xs)
        summaries.append(s)
    check_rows(summaries, r['summary'], 'JSON summary')
    check_rows(summaries, csv_rows(run_dir / 'summary.csv'), 'summary.csv')
    pairs = defaultdict(list)
    for query in q.values():
        if query['cohort'] == 'history':
            pairs[query['pair_id']].append(query)
    require(len(pairs) == 6 and all(len(v) == 2 for v in pairs.values()), 'Invalid historical pairs')
    pair_keys = set()
    for row in r['historical_pairs']:
        pid, mode, rep = row['pair_id'], row['mode'], row['repetition']
        key = (pid, mode, rep)
        require(key not in pair_keys, 'Duplicate historical pair'); pair_keys.add(key)
        a, b = sorted(pairs[pid], key=lambda x: x['as_of'])
        require(a['query'] == b['query'] and a['targets'][0]['path'] == b['targets'][0]['path'], 'Pair definition mismatch')
        ranks = []
        for item, name in ((a, 'before'), (b, 'after')):
            target = item['relevant_ids'][0]; ids = keys[(item['id'], mode, rep)]['ranked_ids']
            rank = ids.index(target) + 1 if target in ids else None
            require(row['target_version_'+name] == target and row['date_'+name] == item['as_of'] and row['rank_'+name] == rank, 'Pair rank/date mismatch')
            ranks.append(rank)
        require(row['path'] == a['targets'][0]['path'] and row['category'] == a['category'], 'Pair path/category mismatch')
        for k in (1,5,10):
            require(row['both_top'+str(k)] == int(all(v is not None and v <= k for v in ranks)), 'Pair success mismatch')
    require(pair_keys == set(itertools.product(pairs, MODES, range(1, reps + 1))), 'Incomplete pair matrix')
    check_rows(r['historical_pairs'], csv_rows(run_dir / 'historical-pairs.csv'), 'historical-pairs.csv')
    stable = sum(len({tuple(x['ranked_ids']) for x in v}) == 1 for v in groups.values())
    print(f'Audit PASS: {len(keys)} requests, {len(summaries)} summary rows, {len(pair_keys)} historical pair rows.')
    print(f'Identical ranking across repetitions: {stable}/{len(groups)} query-mode combinations.')
    print('Recorded index fingerprints unchanged; historical interval checks PASS.')
    print('This offline audit verifies supplied artifacts, not live databases or legal completeness.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    try:
        audit(parser.parse_args().run_dir)
    except (ValueError, KeyError, TypeError, OSError, ZeroDivisionError) as e:
        print('FAIL:', e, file=sys.stderr); sys.exit(1)
