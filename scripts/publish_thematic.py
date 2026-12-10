#!/usr/bin/env python3
"""Incremental publication import after Stage 08, with non-destructive reference resolution."""
import argparse
import copy
import json
import math
import sys
import ingest as ing
import expand_corpus as ext
import publish_history as hist
import publish_relations as rel
import prepare_thematic as theme

REVIEWED=ing.PROCESSED/'thematic.reviewed.json'
SCOPE='thematic_relations_v1'
require=ext.require
COUNTS={'5286-У':6,'2945-У':34,'499-П':84}
# Explicit snippets from the reviewed publications, not regex-inferred relationships.
EDGES=[('5286-У','preamble','IMPLEMENTS','86-ФЗ','№ 86‑ФЗ “О Центральном банке Российской Федерации (Банке России)”'),
 ('5286-У','preamble','IMPLEMENTS','229-ФЗ','№ 229‑ФЗ “Об исполнительном производстве”'),
 ('5286-У','п. 3','CITES','383-П','№ 383‑П “О правилах осуществления перевода денежных средств”'),
 ('5286-У','п. 3','CITES','2945-У','№ 2945‑У “О порядке составления и применения банковского ордера”'),
 ('2945-У','preamble','IMPLEMENTS','86-ФЗ','№86-ФЗ “О Центральном банке Российской Федерации (Банке России)”'),
 ('2945-У','п. 5','CITES','383-П','№383-П “О правилах осуществления перевода денежных средств”'),
 ('499-П','preamble','IMPLEMENTS','115-ФЗ','№ 115-ФЗ “О противодействии легализации (отмыванию) доходов, полученных преступным путем, и финансированию терроризма”'),
 ('499-П','preamble','IMPLEMENTS','86-ФЗ','№ 86-ФЗ “О Центральном банке Российской Федерации (Банке России)”'),
 ('499-П','п. 1.1','CITES','395-1','Федерального закона “О банках и банковской деятельности”')]


def build(base,exp,manifest,profile,data,spec):
    previous=rel.build(base,exp,manifest,profile)
    require(data.get('scope')==spec['scope'] and data.get('reviewed') is True and bool(data.get('review',{}).get('scope')),'Unreviewed thematic corpus')
    docs={d['number']:d for d in data['documents']}; wanted={d['number']:d for d in spec['documents']}
    require(len(data['documents'])==3 and set(docs)==set(wanted)==set(COUNTS),'Unexpected thematic documents')
    for n,d in docs.items():
        require(all(d.get(k)==v for k,v in wanted[n].items()),f'{n}: source manifest mismatch')
        require(len(d['provisions'])==COUNTS[n] and bool(d.get('coverage_note')),f'{n}: unexpected reviewed coverage')
        require(all('first_page' in p and 'last_page' in p for p in d['provisions']),'Missing PDF provenance')
    ing.verify(data)
    graph,rows=ing.plan(data)
    # Store a readable coverage description and explicit immutable import fingerprints.
    by_id={ing.act_id(d):d for d in docs.values()}
    for q,p in graph:
        if q==ing.ACT:p['coverage']=by_id[p['act_id']]['coverage_note']
    for d in docs.values():
        graph.append(('MATCH (e:Edition {id:$id}) SET e.import_fingerprint=$fp',{'id':ext.edition_id(d),'fp':ext.fingerprint(d)}))
        paths={x['path'] for x in d['provisions']}
        # The shared importer already handles nested numbered appendix paths.
        for path in sorted(paths):
            if path.startswith('Приложение 1 / реквизит ') or path.startswith('Приложение 1 / примечание '):
                graph.append((ing.CONTAINS,{'parent':ing.stable(ing.act_id(d),'Приложение 1'),'child':ing.stable(ing.act_id(d),path)}))
    _,_,_,history=previous
    old=history[4]+history[5]
    require(len(old)==329 and len(history[2])==302 and len(rows)==193,'Unexpected corpus size')
    require(len({x['id'] for x in old+rows})==len(old)+len(rows) and all(not x['validity_verified'] for x in rows),'Unexpected passage collision or validity')
    refs={p['number_normalized']:(i,p) for i,(label,p) in previous[0].items() if label=='ReferencedAct'}
    aliases={}
    for n in ('5286-У','2945-У'):
        rid,r=refs[n];d=docs[n]
        require((r['authority'],r['type'],r['adoption_date'])==(d['authority'],d['type'],d['adopted_on']),'Reference identity mismatch')
        aliases[rid]=ing.act_id(d)
    links=[]
    for n,path,kind,target,evidence in EDGES:
        d=docs[n];p,=tuple(p for p in d['provisions'] if p['path']==path)
        require(p['text'].count(evidence)==1,'Evidence not unique: '+n+' '+target)
        s=ing.act_id(d);t=ing.act_id(docs[target]) if target in docs else refs[target][0]
        label='Act' if target in docs else 'ReferencedAct'
        vid=hist.version_id(d,p)
        props={'review_id':ing.stable(SCOPE,s,kind,t),'review_scope':SCOPE,'verified':True,'source_version_id':vid,'source_path':path,'source_url':d['url']+'#page='+str(p['first_page']),'source_sha256':d['source_sha256'],'source_text_sha256':ing.digest(p['text'].encode()),'evidence':evidence,'note':'Связь в первоначальной публикации; актуальность правового регулирования не утверждается.'}
        links.append((s,kind,t,label,props))
    return {'previous':previous,'history':history,'old':old,'new':rows,'graph':graph,'docs':docs,'aliases':aliases,'links':links}


def read(q,p,a):return rel.read_rows(q,p,a)


def check_previous(base,exp,plan,auth):
    # Stage 08 relationships remain physically unchanged; resolved references
    # are an additional identity edge, not rewritten evidence.
    ext.check_baseline(plan['history'][4],auth,base)
    ext.check_baseline(plan['history'][5],auth,exp)
    rel.verify(plan['previous'],auth)
    hist.verify_index(hist.ALIAS,plan['history'][2]);hist.verify_graph(plan['history'][1],auth)


def check_publications(plan,auth,complete=False):
    expected={p['id']:p for p in plan['old']+plan['new']}; old_ids={p['id'] for p in plan['old']}
    hits=hist.all_hits(ing.INDEX);found={h['_id']:h['_source'] for h in hits}
    require(len(found)==len(hits) and old_ids<=set(found)<=set(expected),'Unexpected index IDs; no writes permitted')
    for k,v in found.items():
        require({a:b for a,b in v.items() if a!='embedding'}==expected[k],'Existing passage differs')
        vec=v.get('embedding');require(isinstance(vec,list) and len(vec)==384 and all(type(x) in (float,int) and math.isfinite(x) for x in vec),'Invalid existing vector')
    if complete:require(set(found)==set(expected),'Incomplete publication index')
    # Exact expected new act identity and edition fingerprint, including restart safety.
    for n,d in plan['docs'].items():
        a=ing.act_id(d);eid=ext.edition_id(d);fp=ext.fingerprint(d)
        rs=read('MATCH (a:Act {number_normalized:$number}) OPTIONAL MATCH (a)-[:HAS_EDITION]->(e:Edition) RETURN a.id,e.id,e.import_fingerprint',{'number':n},auth)
        require(not rs or rs==[[a,eid,fp]],'Conflicting act or edition: '+n)
        if complete:require(rs==[[a,eid,fp]],'Missing edition: '+n)
        if rs:
            actual=read('MATCH (a:Act {id:$id})-[:HAS_PROVISION]->(p:Provision)-[:HAS_VERSION]->(v:ProvisionVersion)<-[:INCLUDES]-(e:Edition {id:$edition}) RETURN p.path,v.id,v.text,v.source_sha256,v.source_first_page,v.source_last_page,v.validity_verified',{'id':a,'edition':eid},auth)
            want={p['path']:[p['path'],hist.version_id(d,p),p['text'].strip(),d['source_sha256'],p['first_page'],p['last_page'],False] for p in d['provisions']}
            require(len(actual)==len(want) and all(want.get(r[0])==r for r in actual),'Publication graph mismatch: '+n)
    return found


def check_links(plan,auth,complete=False):
    actual=read('MATCH (r:ReferencedAct)-[:RESOLVES_TO]->(a:Act) RETURN r.id,a.id',{},auth)
    want=set(plan['aliases'].items()); got={tuple(x) for x in actual}
    require(len(got)==len(actual) and got<=want,'Conflicting reference resolutions')
    a=read('MATCH (s)-[r]->(t) WHERE r.review_scope=$scope RETURN s.id,type(r),t.id,properties(r)',{'scope':SCOPE},auth)
    w={p['review_id']:[s,k,t,p] for s,k,t,_,p in plan['links']};f={x[3]['review_id']:x for x in a}
    require(len(f)==len(a) and set(f)<=set(w) and all(w[k]==v for k,v in f.items()),'Conflicting thematic relation evidence')
    if complete:require(got==want and set(f)==set(w),'Incomplete thematic graph')


def verify(base,exp,plan,auth):
    check_previous(base,exp,plan,auth);check_publications(plan,auth,True);check_links(plan,auth,True)
    print('Publication texts, original 329 + new 193 passages, historical 302 passages, reference resolutions and relation evidence: PASS')


def apply(base,exp,plan,auth):
    check_previous(base,exp,plan,auth);found=check_publications(plan,auth);check_links(plan,auth)
    # Never re-index existing passages, including on an identical retry.
    pending=[copy.deepcopy(p) for p in plan['new'] if p['id'] not in found]
    for i in range(0,len(pending),8):
        ing.embedding_batch(pending[i:i+8]);print(f'New embeddings: {min(i+8,len(pending))}/{len(pending)}',flush=True)
    graph=list(plan['graph'])
    for rid,aid in plan['aliases'].items():
        graph.append(('MATCH (r:ReferencedAct {id:$ref}),(a:Act {id:$act}) MERGE (r)-[:RESOLVES_TO]->(a)',{'ref':rid,'act':aid}))
    for s,k,t,label,props in plan['links']:
        require(k in {'CITES','IMPLEMENTS'} and label in {'Act','ReferencedAct'},'Invalid graph type')
        graph.append((f'MATCH (s:Act {{id:$source}}),(t:{label} {{id:$target}}) MERGE (s)-[r:{k} {{review_id:$review_id}}]->(t) ON CREATE SET r += $props',{'source':s,'target':t,'review_id':props['review_id'],'props':props}))
    ing.graph(graph,auth)
    for i in range(0,len(pending),32):
        batch=pending[i:i+32];lines=[]
        for p in batch:lines.extend([json.dumps({'create':{'_index':ing.INDEX,'_id':p['id']}}),json.dumps(p,ensure_ascii=False,allow_nan=False)])
        r=ing.http(ing.SEARCH+'/_bulk','POST',raw=('\n'.join(lines)+'\n').encode())
        require(r.get('errors') is False and len(r.get('items',[]))==len(batch),'Bulk failure; retry identical input after refresh')
    ing.http(ing.SEARCH+'/'+ing.INDEX+'/_refresh','POST');verify(base,exp,plan,auth)
    print('Imported 3 thematic publications; 522 publication passages, 302 historical passages.')


def load_plan():
    base,exp,manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
    return base,exp,build(base,exp,manifest,ext.load(rel.MANIFEST),ext.load(REVIEWED),ext.load(theme.MANIFEST))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['validate','apply','verify']);a=p.parse_args()
    base,exp,plan=load_plan()
    print(f'Thematic: {sum(COUNTS.values())} structural elements, {len(plan["new"])} new passages; {len(plan["aliases"])} reference resolutions; {len(plan["links"])} new evidence relations.')
    if a.command=='validate':print('Validation passed. No database changes.');return
    auth=ext.auth()
    if a.command=='apply':apply(base,exp,plan,auth)
    else:verify(base,exp,plan,auth)

if __name__=='__main__':
    try:main()
    except Exception as exc:print('FAIL:',exc,file=sys.stderr);sys.exit(1)
