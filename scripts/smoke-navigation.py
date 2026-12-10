#!/usr/bin/env python3
"""Read-only smoke test of stage 04 against the two-act historical pilot."""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get('FINLEX_API_URL', 'http://127.0.0.1:8080').rstrip('/')


def get(path, expected=200):
    try:
        with urllib.request.urlopen(BASE + path, timeout=30) as resp:
            if resp.status != expected:
                raise RuntimeError(f'{path}: expected HTTP {expected}, got {resp.status}')
            return json.load(resp)
    except urllib.error.HTTPError as error:
        if error.code == expected:
            return json.load(error)
        raise RuntimeError(f'{path}: HTTP {error.code}: {error.read().decode()}') from error


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def main():
    health = get('/healthz')
    require(health.get('stage') in ('navigation','history','relations','thematic'), 'Stage 04 backend is not running')
    acts = get('/api/v1/acts?limit=100')['items']
    by_number = {a['number_normalized']: a for a in acts}
    for number in ('762-П', '6497-У'):
        require(number in by_number, f'{number} missing from catalog')
    base, amendment = (by_number[n] for n in ('762-П', '6497-У'))
    print('Catalog: PASS', len(acts), 'acts on first page')
    for a, count in ((base, 149), (amendment, 6)):
        path = '/api/v1/acts/' + a['id']
        data = get(path)
        require(data['act']['id'] == a['id'], 'Wrong act identity')
        editions = [e for e in data['editions']['items'] if not e.get('history_profile')]
        require(len(editions) == 1, 'Expected one historical publication per act in pilot')
        edition = editions[0]
        items = get(path + '/provisions?' + urllib.parse.urlencode({'edition_id': edition['id'], 'limit': 200}))['items']
        require(len(items) == count, f'{a["number_normalized"]}: expected {count}, got {len(items)}')
        require(all(p['edition_id'] == edition['id'] for p in items), 'Edition scope not preserved')
        require(len({p['version_id'] for p in items}) == count, 'Duplicate version')
        require(get(path + '/provisions?' + urllib.parse.urlencode({'edition_id': edition['id'], 'limit': 1}))['has_more'], 'Pagination failed')
        if a['id'] == base['id']:
            p = next(p for p in items if p['path'] == 'п. 5.4')
            detail = get('/api/v1/versions/' + p['version_id'])
            v = detail['version']
            require(v['path'] == 'п. 5.4' and v['act']['id'] == base['id'], 'Incorrect detail')
            require('десяти календарных дней' in v['text'], 'Wrong full text')
            require(v['source_sha256'] == edition['source_sha256'] and v['source_url'] and v['source_first_page'] <= v['source_last_page'], 'Missing source evidence')
            require(v['validity_verified'] is False, 'Unverified period wrongly marked verified')
            require(any(s['path'] == 'Глава 5' and s['direction'] == 'parent' for s in detail['structure']['items']), 'Missing parent relation')
            require(any(s['id'] == v['id'] for s in detail['versions']['items']), 'Version missing from history')
            print('Full provision and provenance: PASS', v['path'], 'PDF pages', v['source_first_page'], '-', v['source_last_page'])
        graph = get(path + '/graph')
        require(graph['focus_id'] == a['id'], 'Wrong graph focus')
        require(any(e['type'] == 'AMENDS' and e['source'] == amendment['id'] and e['target'] == base['id'] and e['source_url'] for e in graph['edges']), 'Missing verified directed AMENDS edge')
        require({base['id'], amendment['id']} <= {n['id'] for n in graph['nodes']}, 'Missing graph nodes')
        print(a['number_normalized'] + ': PASS', len(items), 'provisions; AMENDS direction verified')
    # Nonexistent identity versus malformed identifier; no writes performed.
    get('/api/v1/acts/' + '0'*64, 404)
    get('/api/v1/acts/bad', 400)
    get('/api/v1/acts?limit=201', 400)
    print('Input validation and not-found handling: PASS')
    print('Stage 04 navigation smoke checks passed.')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('FAIL:', exc, file=sys.stderr)
        sys.exit(1)
