#!/usr/bin/env python3
"""Read-only smoke checks for the seven-act corpus and resolved graph nodes."""
import importlib.util
import sys
from pathlib import Path
from urllib.parse import urlencode
import ingest as ing
import expand_corpus as ext
import publish_thematic as t
import publish_history as hist


def load(name):
    p=Path(__file__).with_name(name+'.py');s=importlib.util.spec_from_file_location(name,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m


def main():
    nav=load('smoke-navigation');smoke=load('smoke-history');get=nav.get;require=ext.require
    base,exp,plan=t.load_plan();docs=plan['docs'];old=base['documents']+exp['documents'];all_docs=old+list(docs.values())
    require(get('/healthz')['stage']=='thematic','Stage 09 backend not running')
    cat=get('/api/v1/acts?limit=100');acts={a['number_normalized']:a for a in cat['items']}
    require(not cat['has_more'] and len(acts)==len(cat['items'])==7 and set(acts)=={d['number'] for d in all_docs},'Wrong catalog')
    print('Catalog: PASS 7 publication acts')
    for n,d in docs.items():
        aid=ing.act_id(d);path='/api/v1/acts/'+aid;record=get(path);eid=ext.edition_id(d)
        require(record['act']['id']==aid and [e['id'] for e in record['editions']['items']]==[eid],'Unexpected new edition')
        require(record['editions']['items'][0]['coverage']==d['coverage_note'],'Missing edition coverage')
        data=get(path+'/provisions?'+urlencode({'edition_id':eid,'limit':200}));items=data['items']
        want={p['path']:hist.version_id(d,p) for p in d['provisions']}
        require(not data['has_more'] and len(items)==len(want) and {p['path']:p['version_id'] for p in items}==want,'Wrong provision identities')
        print(n+': PASS '+str(len(items))+' structured elements')
    for n,path in [('5286-У','п. 1'),('2945-У','Приложение 1 / реквизит 24'),('499-П','п. 1.1'),('499-П','Приложение 1 / п. 1.1'),('499-П','Приложение 2 / п. 1.1'),('499-П','Приложение 3 / п. 1')]:
        d=docs[n];p=next(p for p in d['provisions'] if p['path']==path);vid=hist.version_id(d,p)
        req={'mode':'exact','filters':{'number':n,'path':path},'limit':5};out=smoke.req('/api/v1/search',req)['results'];require(len(out)==1 and out[0]['provision_version_id']==vid,'Exact lookup failed '+n+' '+path)
        detail=get('/api/v1/versions/'+vid);v=detail['version'];require(v['text']==p['text'] and v['source_first_page']==p['first_page'] and v['source_last_page']==p['last_page'] and v['validity_verified'] is False,'Full text or provenance mismatch')
        if ' / ' in path:
            parent=path.split(' / ')[0]
            if ' / п. ' in path and '.' in path.rsplit(' / п. ',1)[1]:
                candidate=path.rsplit('.',1)[0]
                if any(p['path']==candidate for p in d['provisions']):parent=candidate
            require(any(s['path']==parent and s['direction']=='parent' for s in detail['structure']['items']),'Missing appendix parent')
        req['as_of']='2026-04-01';require(not smoke.req('/api/v1/search',req)['results'],'Unverified publication leaked into historical search')
        print(n+' / '+path+': PASS exact, source and date isolation')
    def graph(n):
        g=get('/api/v1/acts/'+acts[n]['id']+'/graph');require(not g['truncated'],'Graph truncated');return g
    def edge(g,src,k,target):
        return next((e for e in g['edges'] if e['source']==acts[src]['id'] and e['type']==k and e['target']==acts[target]['id']),None)
    for source,kind,target in [('762-П','REPEALS','5286-У'),('762-П','CITES','2945-У'),('7079-У','CITES','2945-У'),('5286-У','CITES','2945-У')]:
        for focus in [source,target]:
            g=graph(focus);e=edge(g,source,kind,target);require(e and e.get('source_version_id') and e.get('evidence'),'Missing resolved relationship '+source+' '+target)
            n=next(n for n in g['nodes'] if n['id']==acts[target if focus==source else source]['id']);require(n.get('node_kind')=='act','Resolved neighbor not navigable')
        print(source+' '+kind+' '+target+': PASS both directions of navigation')
    g=graph('499-П');require(any(e['type']=='IMPLEMENTS' and e['source']==acts['499-П']['id'] and any(n['id']==e['target'] and n['number_normalized']=='115-ФЗ' for n in g['nodes']) for e in g['edges']),'Missing AML legal basis')
    print('499-П -> 115-ФЗ: PASS legal basis')
    counts=[ing.http(ing.SEARCH+'/'+i+'/_count')['count'] for i in [ing.INDEX,hist.ALIAS]];require(counts==[522,302],'Index count mismatch')
    print('Stage 09 thematic publication search, appendix structure, resolved links, and historical isolation: PASS')

if __name__=='__main__':
    try:main()
    except Exception as exc:print('FAIL:',exc,file=sys.stderr);sys.exit(1)
