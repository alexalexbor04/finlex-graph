#!/usr/bin/env python3
"""Read-only integration check after Stage 06.1 publication import."""
import sys
import ingest as ing
import expand_corpus as ext


def require(ok,msg):
    if not ok:
        raise ValueError(msg)


def main():
    base,extension,manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
    _,new,old=ext.checked_plan(base,extension,manifest)
    auth=ext.auth()
    ext.check_baseline(old,auth,base)
    print(f'Baseline: PASS {len(old)} original passages and fingerprints unchanged')
    ext.check_baseline(new,auth,extension)
    print(f'Expansion: PASS {len(new)} passages and fingerprints')
    docs=base['documents']+extension['documents']
    target=next(d for d in docs if d['number']=='762-П')
    for doc in docs:
        rows=ing.graph([('MATCH (a:Act {id:$id})-[:HAS_EDITION]->(e:Edition)-[:INCLUDES]->(v:ProvisionVersion)<-[:HAS_VERSION]-(p:Provision) WHERE e.history_profile IS NULL RETURN count(DISTINCT p),count(DISTINCT v)',{'id':ing.act_id(doc)})],auth)[0]['data']
        expected=len(doc['provisions'])
        require(len(rows)==1 and rows[0]['row']==[expected,expected],f'{doc["number"]}: provision count mismatch')
        if doc.get('amends'):
            rows=ing.graph([('MATCH (a:Act {id:$id})-[r:AMENDS]->(b:Act {id:$target}) WHERE r.verified=true AND r.source_sha256=$hash RETURN count(r)',{'id':ing.act_id(doc),'target':ing.act_id(target),'hash':doc['source_sha256']})],auth)[0]['data']
            require(len(rows)==1 and rows[0]['row']==[1],f'{doc["number"]}: verified AMENDS missing')
        print(f'{doc["number"]}: PASS {expected} provisions'+('; verified AMENDS' if doc.get('amends') else ''))
    count=ing.http(ing.SEARCH+'/'+ing.INDEX+'/_count')['count']
    require(count==len(old)+len(new),'Unexpected index count')
    print(f'Index: PASS {count} passages')
    print('Stage 06.1 publication checks passed. Original publication index unchanged.')

if __name__=='__main__':
    try: main()
    except Exception as exc:
        print('FAIL:',exc,file=sys.stderr);sys.exit(1)
