#!/usr/bin/env python3
"""Read-only smoke tests for the running FinLex stage 03 pilot."""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get('FINLEX_API_URL', 'http://127.0.0.1:8080').rstrip('/')
QUERY = 'Как долго действительно платежное поручение для представления в банк?'
EXPECTED = {'lexical': 'bm25', 'vector': 'opensearch_knn', 'hybrid': 'rrf',
            'hybrid+rerank': 'bge_reranker', 'exact': 'none'}


def search(payload):
    req = urllib.request.Request(BASE + '/api/v1/search',
                                 data=json.dumps(payload, ensure_ascii=False).encode(),
                                 headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=140) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f'HTTP {error.code}: {error.read().decode()}') from error


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def check_response(data, mode, limit, allow_empty=False):
    require(data['mode'] == mode and data['score_kind'] == EXPECTED[mode], 'Incorrect mode or score kind')
    require(data['text_scope'] == 'passage_excerpt', 'Incorrect text scope')
    rows = data['results']
    require(isinstance(rows, list) and len(rows) <= limit and (allow_empty or rows), 'Unexpected result count')
    require(len({x['provision_version_id'] for x in rows}) == len(rows), 'Duplicate version')
    for i, row in enumerate(rows, 1):
        require(row['rank'] == i and row['source_url'] and row['source_sha256'], 'Missing rank or source')
        require('embedding' not in row, 'Raw vector leaked into response')
    return rows


def main():
    for mode in ('lexical', 'vector', 'hybrid', 'hybrid+rerank'):
        result = search({'query': QUERY, 'mode': mode, 'limit': 5})
        rows = check_response(result, mode, 5)
        print(f'\n{mode}: {len(rows)} results, {result["elapsed_ms"]} ms, candidates={result["candidates"]}', flush=True)
        for row in rows:
            print(f'  {row["rank"]}. {row["number_normalized"]} / {row["path"]} / {row["score"]:.6g}', flush=True)
        print('  Expected relevant provision 762-П / п. 5.4 in top 5:',
              any(x['number_normalized'] == '762-П' and x['path'] == 'п. 5.4' for x in rows), flush=True)
    data = search({'mode': 'exact', 'filters': {'number': '№ 762‑П', 'path': 'п. 5.4'}, 'limit': 5})
    rows = check_response(data, 'exact', 5)
    require(len(rows) == 1 and rows[0]['number_normalized'] == '762-П' and rows[0]['path'] == 'п. 5.4', 'Exact lookup failed')
    print('\nExact lookup: PASS', rows[0]['text'], flush=True)
    # Amendment publications are outside the verified main-text history scope.
    data = search({'mode': 'lexical', 'query': QUERY, 'as_of': '2023-08-11', 'filters': {'number': '6497-У'}, 'limit': 5})
    rows = check_response(data, 'lexical', 5, allow_empty=True)
    require(not rows, 'History must not return unverified amendment publications')
    print('As-of filter: PASS (unverified amendment excluded)', flush=True)
    data = search({'mode': 'hybrid', 'query': QUERY, 'filters': {'number': '999999-П'}, 'limit': 5})
    rows = check_response(data, 'hybrid', 5, allow_empty=True)
    require(not rows, 'Metadata filtering failed')
    print('Hybrid metadata filter: PASS (unknown act)', flush=True)
    print('\nStage 03 smoke checks passed. Ranking observations are not a formal quality evaluation.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'FAIL: {exc}', file=sys.stderr)
        sys.exit(1)
