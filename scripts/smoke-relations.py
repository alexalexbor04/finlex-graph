#!/usr/bin/env python3
"""Check every new reviewed relation, its source, and separation from searchable acts."""
import sys
import expand_corpus as ext
import ingest as ing
import publish_relations as rel
import publish_history as hist

# Existing HTTP helpers are reusable; this script never writes to the databases.
import importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location('navigation',Path(__file__).with_name('smoke-navigation.py'));nav=importlib.util.module_from_spec(spec);spec.loader.exec_module(nav)


def main():
    req=nav.get;require=ext.require
    require(req('/healthz')['stage']=='relations','Stage 08 backend not running')
    base,exp,manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
    nodes,rows,sources,_=rel.build(base,exp,manifest,ext.load(rel.MANIFEST))
    catalog=req('/api/v1/acts?limit=100');acts=catalog['items'];expected={ing.act_id(d) for d in base['documents']+exp['documents']}
    require(not catalog['has_more'] and {a['id'] for a in acts}==expected,'Unexpected searchable catalog')
    print('Catalog: PASS 4 full-text acts; reference-only nodes excluded')
    found=set()
    for a in acts:
        graph=req('/api/v1/acts/'+a['id']+'/graph');by_id={n['id']:n for n in graph['nodes']}
        require(graph['focus_id']==a['id'] and not graph['truncated'],'Unexpected graph scope/truncation')
        old=[e for e in graph['edges'] if e['type']=='AMENDS'];require(len(old)==(3 if a['number_normalized']=='762-П' else 1),'Missing original AMENDS edges')
        edges={e['review_id']:e for e in graph['edges'] if e.get('review_id')};require(len(edges)==sum(bool(e.get('review_id')) for e in graph['edges']),'Duplicate reviewed edge in API');want=[r for r in rows if sources[r['props']['source_version_id']][1]==a['id']]
        require(set(edges)=={r['props']['review_id'] for r in want},'Wrong relation set or duplicate')
        for r in want:
            p=r['props'];e=edges[p['review_id']];n=by_id[r['target']];label,target=nodes[r['target']]
            require(e['source']==a['id'] and e['target']==r['target'] and e['type']==r['type'],'Wrong graph edge direction')
            require(all(e.get(k)==p[k] for k in ('review_id','source_path','source_version_id','source_url','source_sha256','evidence','note')),'Evidence mismatch')
            require(n['node_kind']==('term' if label=='Term' else 'reference'),'Missing node classification')
            require(n['number_normalized']==(target['name'] if label=='Term' else target['number_normalized']),'Wrong neighbor identity')
            detail=req('/api/v1/versions/'+p['source_version_id'])['version'];require(detail['path']==p['source_path'] and p['evidence'] in detail['text'] and not detail['validity_verified'],'Wrong source provision')
            found.add(p['review_id'])
        print(f'{a["number_normalized"]}: PASS {len(want)} reviewed relationships')
    require(len(found)==len(rows),'Missing reviewed relationships')
    rid=next(k for k,(label,_) in nodes.items() if label=='ReferencedAct');req('/api/v1/acts/'+rid,404)
    counts=[ing.http(ing.SEARCH+'/'+index+'/_count')['count'] for index in (ing.INDEX,hist.ALIAS)]
    require(counts==[329,302],'Search index counts changed')
    print('Stage 08 relations, source navigation and index isolation: PASS')

if __name__=='__main__':
    try:main()
    except Exception as exc:print('FAIL:',exc,file=sys.stderr);sys.exit(1)
