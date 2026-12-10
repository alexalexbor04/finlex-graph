#!/usr/bin/env python3
"""Read-only smoke test of default mode and publication/date isolation."""
import json
import sys
import urllib.request


def search(body):
    req = urllib.request.Request('http://127.0.0.1:8080/api/v1/search',
                                 data=json.dumps(body).encode(),
                                 headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req, timeout=60) as response:
        return json.load(response)


def main():
    for day in (None, '2026-04-01'):
        body = {'query': '\u0421\u0440\u043e\u043a \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u044f \u043f\u043b\u0430\u0442\u0435\u0436\u043d\u043e\u0433\u043e \u043f\u043e\u0440\u0443\u0447\u0435\u043d\u0438\u044f', 'limit': 5}
        if day:
            body['as_of'] = day
        implicit = search(body)
        explicit = search({**body, 'mode':'vector'})
        if implicit['mode'] != 'vector' or implicit['score_kind'] != 'opensearch_knn' or not implicit['results'] or not implicit.get('warnings'):
            raise ValueError('Missing default mode, results or legal scope warning')
        if [x['provision_version_id'] for x in implicit['results']] != [x['provision_version_id'] for x in explicit['results']]:
            raise ValueError('Default differs from explicit vector')
        if day:
            if not all(x['validity_verified'] and x['valid_from'] <= day < x['valid_to'] for x in implicit['results']):
                raise ValueError('Historical interval violation')
        elif not all(not x['validity_verified'] for x in implicit['results']):
            raise ValueError('History leaked into publication results')
        print(f'{day or "publication"}: PASS default E5 and scope warning')
    if search({'query': 'test', 'mode':'hybrid', 'limit': 1})['mode'] != 'hybrid':
        raise ValueError('Explicit hybrid mode changed')
    print('Stage 11 release smoke checks passed.')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print('FAIL:', e, file=sys.stderr); sys.exit(1)
