#!/usr/bin/env python3
"""Publish explicitly reviewed publication-level evidence, without changing either search index."""
import argparse
from collections import Counter
import datetime as dt
import sys
import ingest as ing
import expand_corpus as ext
import publish_history as hist

MANIFEST=ing.ROOT/'data/relations.reviewed.json'
SCOPE='publication_relation_review_v1'
TYPES={'CITES','IMPLEMENTS','REPEALS','DEFINES'}
require=ext.require


def build(base,expansion,source_manifest,review):
    # Reuse the checks of Stage 07, including original PDF hashes and reviewed fingerprints.
    history=hist.build(base,expansion,source_manifest)
    require(review.get('scope')==SCOPE and review.get('reviewed') is True and bool(review.get('review_note')),'Unreviewed relation profile')
    docs={d['number']:d for d in base['documents']+expansion['documents']}
    refs={}
    nodes={}
    for r in review['references']:
        n=ing.number(r['number']);require(n==r['number'] and n not in refs and n not in docs,'Duplicate or already loaded reference')
        dt.date.fromisoformat(r['adopted_on'])
        require(all(isinstance(r[k],str) and r[k].strip() for k in ('title','type','authority')),'Invalid reference identity')
        rid=ing.stable('referenced_act',r['authority'],r['type'],n,r['adopted_on'])
        refs[n]=rid
        nodes[rid]=('ReferencedAct',{'id':rid,'number_normalized':n,'title':r['title'],'type':r['type'],'authority':r['authority'],'adoption_date':r['adopted_on'],'metadata_only':True,'review_scope':SCOPE})
    rows=[]; seen=set();used=set(); sources={}
    for rel in review['relations']:
        kind=rel['type'];require(kind in TYPES,'Unsupported relationship type')
        doc=docs[rel['source']];aid=ing.act_id(doc)
        item,=tuple(p for p in doc['provisions'] if p['path']==rel['path'])
        text=item['text'].strip();vid=hist.version_id(doc,item)
        require(ing.digest(text.encode())==rel['source_text_sha256'],'Evidence source text hash mismatch')
        evidence=rel['evidence'];require(isinstance(evidence,str) and len(evidence)>8 and text.count(evidence)==1 and bool(rel['note']),'Evidence missing or ambiguous')
        if kind=='IMPLEMENTS':require(item['path']=='preamble' and 'на основании' in text.lower(),'Missing legal-basis wording')
        if kind=='REPEALS':
            require(item['path']=='п. 10.3' and 'признать утратившими силу' in text,'Missing explicit repeal wording')
            first=ing.REFERENCE.search(evidence)
            require(first is not None and ing.number(first.group(1))==rel['target'],'Wrong explicit repeal target')
        if kind=='DEFINES':
            name=rel['term'];require(name==rel['target'] and 'далее' in evidence and evidence.endswith('— '+name+')'),'Missing scoped term wording')
            target=ing.stable('term',aid,name.casefold()); source=vid
            nodes[target]=('Term',{'id':target,'name':name,'normalized_name':name.casefold(),'scope':aid,'review_scope':SCOPE})
        else:
            require(rel['target'] in refs,'Unresolved target identity')
            target=refs[rel['target']];source=aid
            # The number 395-1 is spelled 395-I in one publication and only named in the others.
            if rel['target']=='395-1':require('О банках и банковской деятельности' in evidence,'Wrong banking-law evidence')
            else:require(ing.number(rel['target']) in ing.number(evidence),'Target number missing from evidence')
        require((source,kind,target) not in seen,'Duplicate reviewed edge');seen.add((source,kind,target));used.add(target)
        props={'review_id':ing.stable(SCOPE,source,kind,target),'review_scope':SCOPE,'verified':True,'source_version_id':vid,'source_path':item['path'],'source_url':doc['url']+'#page='+str(item['first_page']),'source_sha256':doc['source_sha256'],'source_text_sha256':rel['source_text_sha256'],'evidence':evidence,'note':rel['note']}
        rows.append({'source':source,'target':target,'type':kind,'props':props})
        sources[vid]=[vid,aid,item['path'],text,doc['source_sha256']]
    require(set(nodes)==used and bool(rows),'Unused or empty review nodes')
    return nodes,rows,sources,history


def read_rows(q,p,auth):return [r['row'] for r in ing.graph([(q,p)],auth)[0]['data']]


def check_inputs(base,exp,plan,auth):
    nodes,rows,sources,history=plan
    _,records,passages,_,old,new=history
    ext.check_baseline(old,auth,base);ext.check_baseline(new,auth,exp)
    hist.verify_index(ing.INDEX,old+new);hist.verify_index(hist.ALIAS,passages);hist.verify_graph(records,auth)
    actual=read_rows('MATCH (a:Act)-[:HAS_PROVISION]->(p:Provision)-[:HAS_VERSION]->(v:ProvisionVersion) WHERE v.id IN $ids RETURN v.id,a.id,p.path,v.text,v.source_sha256',{'ids':sorted(sources)},auth)
    require(len(actual)==len(sources) and all(sources.get(r[0])==r for r in actual) and {r[0] for r in actual}==set(sources),'Canonical source versions missing or changed')
    # Avoid silently creating a separate reference if a target has already been imported.
    ref_numbers=[p['number_normalized'] for label,p in nodes.values() if label=='ReferencedAct']
    require(not read_rows('MATCH (a:Act) WHERE a.number_normalized IN $numbers RETURN a.id',{'numbers':ref_numbers},auth),'Reference target already loaded; explicit reconciliation required')


def expected_edges(rows):
    return {r['props']['review_id']:[r['source'],r['type'],r['target'],r['props']] for r in rows}


def verify(plan,auth,partial=False):
    nodes,rows,_,_=plan
    existing=read_rows('MATCH (s)-[r]->(t) WHERE r.review_scope=$scope RETURN s.id,type(r),t.id,properties(r)',{'scope':SCOPE},auth)
    want=expected_edges(rows)
    found={r[3]['review_id']:r for r in existing}
    require(len(found)==len(existing) and set(found)<=set(want) and all(want[k]==v for k,v in found.items()),'Conflicting reviewed relationships')
    stored=read_rows('MATCH (n) WHERE n.review_scope=$scope AND (n:ReferencedAct OR n:Term) RETURN n.id,labels(n),properties(n)',{'scope':SCOPE},auth)
    require(len(stored)==len({r[0] for r in stored}) and all(r[0] in nodes and nodes[r[0]][0] in r[1] and nodes[r[0]][1]==r[2] for r in stored),'Conflicting review nodes')
    if not partial:require(set(found)==set(want) and {r[0] for r in stored}==set(nodes),'Incomplete relation profile')


def graph_plan(plan):
    nodes,rows,_,_=plan
    statements=[]
    for label,props in nodes.values():
        require(label in ('ReferencedAct','Term'),'Unexpected label')
        statements.append((f'MERGE (n:{label} {{id:$id}}) ON CREATE SET n += $props RETURN count(n)',{'id':props['id'],'props':props}))
    for r in rows:
        kind=r['type'];require(kind in TYPES,'Unexpected relation type')
        source,target=('ProvisionVersion','Term') if kind=='DEFINES' else ('Act','ReferencedAct')
        statements.append((f'MATCH (s:{source} {{id:$source}}),(t:{target} {{id:$target}}) MERGE (s)-[r:{kind} {{review_id:$review_id}}]->(t) ON CREATE SET r += $props RETURN count(r)',{'source':r['source'],'target':r['target'],'review_id':r['props']['review_id'],'props':r['props']}))
    return statements


def apply(base,exp,plan,auth):
    check_inputs(base,exp,plan,auth);verify(plan,auth,partial=True)
    # Reject same-id nodes belonging to another profile before performing writes.
    nodes=plan[0]
    existing=read_rows('MATCH (n) WHERE n.id IN $ids RETURN n.id,labels(n),properties(n)',{'ids':sorted(nodes)},auth)
    require(len(existing)==len({r[0] for r in existing}) and all(nodes[r[0]][0] in r[1] and nodes[r[0]][1]==r[2] for r in existing),'Reference or term identity collision')
    ing.graph([('CREATE CONSTRAINT referenced_act_id IF NOT EXISTS FOR (n:ReferencedAct) REQUIRE n.id IS UNIQUE',{})],auth)
    result=ing.graph(graph_plan(plan),auth)
    require(len(result)==len(graph_plan(plan)) and all(x['data'] and x['data'][0]['row']==[1] for x in result),'Graph write did not match exactly one entity')
    verify(plan,auth);check_inputs(base,exp,plan,auth)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['validate','apply','verify']);args=p.parse_args()
    base,exp,manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
    plan=build(base,exp,manifest,ext.load(MANIFEST));nodes,rows,_,_=plan
    c=Counter(r['type'] for r in rows)
    print(f'Relations: {sum(label=="ReferencedAct" for label,_ in nodes.values())} reference nodes, {sum(label=="Term" for label,_ in nodes.values())} terms; '+', '.join(f'{k}={c[k]}' for k in sorted(c)))
    if args.command=='validate':print('Validation passed. No database changes.');return
    auth=ext.auth()
    if args.command=='apply':apply(base,exp,plan,auth)
    else:check_inputs(base,exp,plan,auth);verify(plan,auth)
    print('Relation evidence and original 329 + historical 302 passages: PASS')

if __name__=='__main__':
    try:main()
    except Exception as exc:print('FAIL:',exc,file=sys.stderr);sys.exit(1)
