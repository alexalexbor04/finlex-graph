#!/usr/bin/env python3
"""Publish bounded, reproducible main-text history of 762-P separately from publications."""
import argparse
import json
import math
import sys
import datetime as dt
import ingest as ing
import expand_corpus as ext
import preview_history_2026 as hist
import preview_history as prev

START = '2022-04-01'
END = '2026-12-10'  # exclusive coverage boundary, NOT a repeal date
SCOPE = '762_P_main_text_history_reviewed_through_2026_12_09'
INDEX = 'passages-history-v1-data'
ALIAS = 'passages-history-v1'

def require(ok, message):
    if not ok:
        raise ValueError(message)


def version_id(doc, item):
    return ing.stable(ing.stable(ing.act_id(doc), item['path']), ext.edition_id(doc), ing.digest(item['text'].strip().encode()))


def build(base, expansion, manifest):
    _, extra, old = ext.checked_plan(base, expansion, manifest)
    candidate = hist.build(base, expansion)  # checks exact reviewed fingerprints and all 13 operations
    docs = {d['number']:d for d in base['documents']+expansion['documents']}
    target = docs['762-П']; a=ing.act_id(target)
    originals = prev.by_path(target)
    start_text=originals['п. 10.1']['text']
    require('вступают в силу с 1 апреля 2022 года' in start_text, 'Base effective-date evidence missing')
    require(target['published_on']=='2021-08-30', 'Base publication mismatch')
    # 6104-U modifies appendices only; 6497-U and 7079-U are the checked main-text amendments.
    require(all('приложении' in prev.by_path(docs['6104-У'])[p]['text'] for p in ['п. 1.1','п. 1.2']), 'Unexpected 6104-U scope')
    changes = {r['path']:r for r in candidate['changes_2023']+candidate['changes_2026']}
    require(len(changes)==13, 'Unexpected overlapping edits')
    records=[]; editions={}; passages=[]; links=[]
    dates={START:'762-П','2023-08-11':'6497-У','2026-04-01':'7079-У'}
    for d, n in dates.items():
        doc=docs[n]; eid=ing.stable(a,SCOPE,d)
        editions[d]={'id':eid,'act_id':a,'label': ('Исходные пункты: проверенный период с '+d if d==START else 'Реконструированные изменённые пункты с '+d),
            'publication_date':doc['published_on'],'source_url':doc['url']+'#page='+str(doc['first_page']), 'source_sha256':doc['source_sha256'],'coverage':SCOPE,'history_profile':SCOPE}
    def source_ids(sources):
        result=[]
        for s in sources:
            d=docs[s['act_number']]; p=prev.by_path(d)[s['path']]
            require(s['text_sha256']==ing.digest(p['text'].encode()),'Source text hash mismatch')
            result.append(version_id(d,p))
        return sorted(set(result))
    def add(path,text,begin,end,sources,main,prior=None):
        require(START<=begin<end<=END,'Invalid coverage interval')
        e=editions[begin]['id']; p=ing.stable(a,path); v=ing.stable(p,e,ing.digest(text.encode()));
        record={'id':v,'act_id':a,'edition_id':e,'provision_id':p,'path':path,'text':text,'source_url':main['url'],'source_sha256':main['source_sha256'],
                'source_first_page':main['first_page'],'source_last_page':main['last_page'],'valid_from':begin,'valid_to':end,'validity_verified':True,
                'history_profile':SCOPE,'sources_json':json.dumps(sources,ensure_ascii=False),'source_version_ids':source_ids(sources),'prior_version_id':prior}
        records.append(record)
        for i,chunk in enumerate(ing.chunks(text)):
            passages.append({k:record[k] for k in ('act_id','edition_id','provision_id','path','source_url','source_sha256','valid_from','valid_to','validity_verified')} | {
                'id':ing.stable(v,i),'provision_version_id':v,'number_normalized':ing.number(target['number']),'act_type':target['type'],'topic':target['topic'],'title':target['title'],'text':chunk})
        return v
    for path,item in originals.items():
        if not path.startswith('п. '): continue
        change=changes.get(path); src=prev.source(target,item)
        until=change['effective_on_candidate'] if change else END
        prior=add(path,item['text'],START,until,[src,prev.source(target,originals['п. 10.1'])],src)
        if change:
            require(change['before']==item['text'],'Amendment base mismatch')
            sources=change['sources']; add(path,change['after'],until,END,sources,sources[1],prior)
    for path,change in changes.items():
        if path not in originals:
            require(change['operation']=='add' and change['before'] is None,'Unsupported new provision')
            add(path,change['after'],change['effective_on_candidate'],END,change['sources'],change['sources'][0])
            links.append({'parent':ing.stable(a,'Глава 1'),'child':ing.stable(a,path)})
    require(len(records)==151 and len({r['provision_id'] for r in records})==139,'Unexpected history counts')
    require(len({p['id'] for p in passages})==len(passages),'Duplicate passage IDs')
    require(not set(p['id'] for p in passages)&set(p['id'] for p in old+extra),'Publication ID collision')
    groups={}
    for r in records: groups.setdefault(r['path'],[]).append(r)
    for path,rs in groups.items():
        rs.sort(key=lambda r:r['valid_from'])
        require(rs[0]['valid_from']==(changes[path]['effective_on_candidate'] if path not in originals else START) and rs[-1]['valid_to']==END,'Gap in reviewed history')
        require(all(x['valid_to']==y['valid_from'] for x,y in zip(rs,rs[1:])), 'Overlap or gap')
    return list(editions.values()),records,passages,links,old,extra

EDITION='''MATCH (a:Act {id:$act_id}) MERGE (e:Edition {id:$id}) SET e += $props MERGE (a)-[:HAS_EDITION]->(e) RETURN count(e)'''
VERSION='''MATCH (a:Act {id:$act_id}), (e:Edition {id:$edition_id})
MERGE (p:Provision {id:$provision_id}) ON CREATE SET p.path=$path,p.act_id=$act_id
MERGE (a)-[:HAS_PROVISION]->(p) MERGE (v:ProvisionVersion {id:$id}) SET v += $props
MERGE (p)-[:HAS_VERSION]->(v) MERGE (e)-[:INCLUDES]->(v) RETURN count(v)'''
DERIVED='''MATCH (v:ProvisionVersion {id:$id}), (s:ProvisionVersion {id:$source}) MERGE (v)-[:DERIVED_FROM]->(s) RETURN count(s)'''
SUPERSEDES='''MATCH (v:ProvisionVersion {id:$id}), (s:ProvisionVersion {id:$prior}) MERGE (v)-[:SUPERSEDES]->(s) RETURN count(s)'''


def graph_plan(editions,records,links):
    statements=[]
    for e in editions: statements.append((EDITION,{'act_id':e['act_id'],'id':e['id'],'props':{k:v for k,v in e.items() if k!='id'}}))
    for r in records:
        statements.append((VERSION,{**{k:r[k] for k in ('act_id','edition_id','provision_id','path','id')},'props':{k:v for k,v in r.items() if k not in ('id','path','act_id','source_version_ids','prior_version_id')}}))
        for s in r['source_version_ids']: statements.append((DERIVED,{'id':r['id'],'source':s}))
        if r['prior_version_id']: statements.append((SUPERSEDES,{'id':r['id'],'prior':r['prior_version_id']}))
    for link in links: statements.append((ing.CONTAINS+' RETURN count(c)',link))
    return statements


def all_hits(index, source=True):
    result=ing.http(ing.SEARCH+'/'+index+'/_search?allow_partial_search_results=false','POST',{'size':1000,'track_total_hits':True,'_source':source,'query':{'match_all':{}}})
    h=result['hits']; require(not result['timed_out'] and result['_shards']['failed']==0 and h['total']['relation']=='eq' and h['total']['value']==len(h['hits']), 'Incomplete snapshot')
    return h['hits']


def verify_index(index, rows):
    hits=all_hits(index); expected={p['id']:{k:v for k,v in p.items() if k!='embedding'} for p in rows}
    require(set(x['_id'] for x in hits)==set(expected),'History index ID mismatch')
    for h in hits:
        actual=h['_source']; require({k:v for k,v in actual.items() if k!='embedding'}==expected[h['_id']],'History index payload mismatch')
        vector=actual.get('embedding');require(isinstance(vector,list) and len(vector)==384 and all(math.isfinite(x) for x in vector),'History vector invalid')


def verify_graph(records, auth):
    query='MATCH (p:Provision)-[:HAS_VERSION]->(v:ProvisionVersion {history_profile:$scope})<-[:INCLUDES]-(e:Edition) RETURN v.id,v.text,v.valid_from,v.valid_to,v.validity_verified,p.id,e.id,v.sources_json,v.source_url,v.source_sha256,v.source_first_page,v.source_last_page'
    data=ing.graph([(query,{'scope':SCOPE})],auth)[0]['data']
    expected={r['id']:[r['id'],r['text'],r['valid_from'],r['valid_to'],True,r['provision_id'],r['edition_id'],r['sources_json'],r['source_url'],r['source_sha256'],r['source_first_page'],r['source_last_page']] for r in records}
    require(len(data)==len(expected) and {x['row'][0] for x in data}==set(expected) and all(expected.get(x['row'][0])==x['row'] for x in data),'History graph mismatch')
    query='MATCH (v:ProvisionVersion {history_profile:$scope})-[r:DERIVED_FROM|SUPERSEDES]->(s:ProvisionVersion) RETURN v.id,type(r),s.id'
    data=ing.graph([(query,{'scope':SCOPE})],auth)[0]['data']
    want={(r['id'],'DERIVED_FROM',s) for r in records for s in r['source_version_ids']} | {(r['id'],'SUPERSEDES',r['prior_version_id']) for r in records if r['prior_version_id']}
    require(len(data)==len(want) and {tuple(x['row']) for x in data}==want,'History provenance edge mismatch')


def apply(base, expansion, plan):
    editions,records,rows,links,old,extra=plan; auth=ext.auth()
    ext.check_baseline(old,auth,base); ext.check_baseline(extra,auth,expansion)
    published=all_hits(ing.INDEX)
    require(set(h['_id'] for h in published)=={p['id'] for p in old+extra},'Unexpected publication corpus')
    # Reject unexpected aliases/indices and conflicting partial runs. No delete operations.
    def get_or_none(url):
        try: return ing.http(url)
        except RuntimeError as exc:
            if 'HTTP 404:' in str(exc): return None
            raise
    root=ing.SEARCH
    alias=get_or_none(root+'/_alias/'+ALIAS)
    if alias is not None: require(set(alias)=={INDEX},'Unexpected alias target')
    index=get_or_none(root+'/'+INDEX)
    if index is None:
        require(alias is None,'Alias without expected index')
        mapping=ext.load(ing.ROOT/'infra/opensearch/passages.json');mapping['mappings']['_meta']={'history_profile':SCOPE}
        require(ing.http(root+'/'+INDEX,'PUT',mapping).get('acknowledged') is True,'Index creation failed')
    else:
        require(index[INDEX]['mappings'].get('_meta',{}).get('history_profile')==SCOPE,'Existing history index belongs to another profile')
        expected={p['id']:{k:v for k,v in p.items() if k!='embedding'} for p in rows}
        for h in all_hits(INDEX):
            require(h['_id'] in expected and {k:v for k,v in h['_source'].items() if k!='embedding'}==expected[h['_id']], 'Conflicting history index row')
    # Validate canonical source nodes and preexisting history nodes before MERGE.
    sources=sorted({s for r in records for s in r['source_version_ids']})
    source_rows=ing.graph([('MATCH (v:ProvisionVersion) WHERE v.id IN $ids RETURN v.id,v.text',{'ids':sources})],auth)[0]['data']
    canonical={version_id(d,p):p['text'].strip() for d in base['documents']+expansion['documents'] for p in d['provisions']}
    require(len(source_rows)==len(sources) and {x['row'][0] for x in source_rows}==set(sources) and all(canonical.get(x['row'][0])==x['row'][1] for x in source_rows),'Missing or changed canonical source versions')
    if alias is not None:
        verify_index(ALIAS,rows);verify_graph(records,auth);print('History already published; verified unchanged.');return
    # Reuse vectors only when input text, path and title are identical to the existing index.
    vectors={(h['_source']['title'],h['_source']['path'],h['_source']['text']):h['_source']['embedding'] for h in published if h['_source']['number_normalized']=='762-П'}
    missing=[]
    for p in rows:
        v=vectors.get((p['title'],p['path'],p['text']))
        if v is not None: p['embedding']=v
        else: missing.append(p)
    print(f'Reused {len(rows)-len(missing)} embeddings; new {len(missing)}',flush=True)
    for i in range(0,len(missing),8):
        ing.embedding_batch(missing[i:i+8]);print(f'New embeddings: {min(i+8,len(missing))}/{len(missing)}',flush=True)
    # One graph transaction; staged index is not exposed to date-search until all checks pass.
    result=ing.graph(graph_plan(editions,records,links),auth)
    require(all(x['data'] and x['data'][0]['row']==[1] for x in result),'Graph write did not match exactly one node')
    verify_graph(records,auth)
    for i in range(0,len(rows),32):
        batch=rows[i:i+32]; lines=[]
        for p in batch: lines.extend([json.dumps({'index':{'_index':INDEX,'_id':p['id']}}),json.dumps(p,ensure_ascii=False,allow_nan=False)])
        res=ing.http(root+'/_bulk','POST',raw=('\n'.join(lines)+'\n').encode());require(res.get('errors') is False and len(res['items'])==len(batch),'History bulk write failed; retry same input')
    ing.http(root+'/'+INDEX+'/_refresh','POST');verify_index(INDEX,rows)
    require(ing.http(root+'/_aliases','POST',{'actions':[{'add':{'index':INDEX,'alias':ALIAS}}]}).get('acknowledged') is True,'History alias publication failed')
    print(f'Published {len(records)} history versions, {len(rows)} passages. Original 329 passages unchanged.')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['validate','apply','verify']);args=p.parse_args()
    base,expansion,manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
    plan=build(base,expansion,manifest);e,r,rows,links,old,extra=plan
    print(f'History: {len(e)} partial editions, {len({x["path"] for x in r})} paths, {len(r)} versions, {len(rows)} passages; [{START}, {END}).')
    if args.command=='validate': print('Validation passed. No database changes.');return
    if args.command=='apply': apply(base,expansion,plan)
    else:
        auth=ext.auth();ext.check_baseline(old,auth,base);ext.check_baseline(extra,auth,expansion);verify_graph(r,auth);verify_index(ALIAS,rows);print('History and publications: PASS')

if __name__=='__main__':
    try: main()
    except Exception as exc: print('FAIL:',exc,file=sys.stderr);sys.exit(1)
