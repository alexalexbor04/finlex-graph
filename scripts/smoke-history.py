#!/usr/bin/env python3
"""Read-only integration tests of the date-aware API and historical provenance."""
import json
import os
import sys
import urllib.error
import urllib.request
import publish_history as h
import expand_corpus as ext

BASE=os.environ.get('FINLEX_API_URL','http://127.0.0.1:8080').rstrip('/')

def req(path,payload=None,status=200):
    r=urllib.request.Request(BASE+path,data=None if payload is None else json.dumps(payload,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(r,timeout=140) as res:
            h.require(res.status==status,f'Unexpected status {res.status} for {path}')
            return json.load(res)
    except urllib.error.HTTPError as e:
        if e.code==status:return json.load(e)
        raise RuntimeError(f'{path}: HTTP {e.code}: {e.read().decode()}') from e


def exact(path,day,number='762-П'):
    return req('/api/v1/search',{'mode':'exact','filters':{'number':number,'path':path},'as_of':day,'limit':5})['results']


def main():
    h.require(req('/healthz')['stage'] in ('history','relations','thematic'),'Stage 07 backend is not running')
    base,exp,manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
    _,records,_,_,_,_=h.build(base,exp,manifest)
    for r in records:
        # Every changed version starts at an actual amendment boundary.
        if r['valid_from']==h.START:continue
        day=r['valid_from'];rows=exact(r['path'],day)
        h.require(len(rows)==1 and rows[0]['provision_version_id']==r['id'],f'Boundary lookup failed: {r["path"]} {day}')
        d=req('/api/v1/versions/'+r['id']);v=d['version']
        h.require(v['text']==r['text'] and v['validity_verified'] and v['valid_from']==day and v['valid_to']==h.END and v['sources']==json.loads(r['sources_json']),'Full text or provenance mismatch')
        before=(h.dt.date.fromisoformat(day)-h.dt.timedelta(days=1)).isoformat();previous=exact(r['path'],before)
        if r['prior_version_id']:
            h.require(len(previous)==1 and previous[0]['provision_version_id']==r['prior_version_id'],'Previous version mismatch')
            h.require(any(x['id']==r['prior_version_id'] for x in d['versions']['items']),'Prior version missing from navigation')
        else:h.require(not previous,'Provision returned before it existed')
        print(f'{r["path"]}: PASS {before} -> {day}',flush=True)
    for day in [h.START,'2026-12-09']:
        rows=exact('п. 5.4',day)
        h.require(len(rows)==1 and 'десяти календарных дней' in rows[0]['text'],'Unchanged provision missing')
    for day in ['2022-03-31',h.END]:
        req('/api/v1/search',{'mode':'exact','as_of':day,'filters':{'number':'762-П','path':'п. 5.4'}},400)
    h.require(not exact('п. 1.1','2026-04-01','7079-У'),'Date query leaked an amendment publication')
    for day in ['2026-03-31','2026-04-01']:
        for mode in ['lexical','vector','hybrid']:
            out=req('/api/v1/search',{'mode':mode,'query':'Реквизиты платежного распоряжения','as_of':day,'filters':{'number':'762-П','path':'п. 1.12'},'limit':5})
            rows=out['results'];expected=next(r for r in records if r['path']=='п. 1.12' and r['valid_from']<=day<r['valid_to'])
            h.require(len(rows)==1 and rows[0]['provision_version_id']==expected['id'],f'{mode} returned wrong version on {day}')
            print(f'{mode} {day}: PASS ({out["elapsed_ms"]} ms)',flush=True)
    raw=req('/api/v1/search',{'mode':'exact','filters':{'number':'762-П','path':'п. 1.12'},'limit':5})['results']
    h.require(len(raw)==1 and raw[0]['validity_verified'] is False,'Publication search changed')
    print('Stage 07 historical search, provenance, coverage and publication isolation: PASS')

if __name__=='__main__':
    try:main()
    except Exception as exc:print('FAIL:',exc,file=sys.stderr);sys.exit(1)
