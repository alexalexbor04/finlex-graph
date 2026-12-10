#!/usr/bin/env python3
"""Add reviewed official publications to the baseline, without rewriting it."""
import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
import math
import re
import ingest as ing

MANIFEST = ing.ROOT / 'data/expansion-sources.json'
PILOT = ing.PROCESSED / 'pilot.reviewed.json'
DRAFT = ing.PROCESSED / 'expansion.json'
REVIEWED = ing.PROCESSED / 'expansion.reviewed.json'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save_new(path, value):
    with path.open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write('\n')


def prepare():
    require(not DRAFT.exists(), f'{DRAFT} already exists; preserve the previous draft first')
    ing.RAW.mkdir(parents=True, exist_ok=True)
    ing.PROCESSED.mkdir(parents=True, exist_ok=True)
    manifest = load(MANIFEST)
    data = {'scope': manifest['scope'], 'reviewed': False, 'documents': []}
    for spec in manifest['documents']:
        path = ing.download(spec)
        text_path = ing.PROCESSED / (path.stem + '.candidate.txt')
        # Full selected pages, including shared pages, are preserved for review.
        # Do not silently crop by a guessed text boundary.
        subprocess.run(['pdftotext', '-f', str(spec['first_page']), '-l', str(spec['last_page']), '-enc', 'UTF-8', str(path), str(text_path)], check=True)
        text = text_path.read_text(encoding='utf-8')
        require(len(re.findall('[А-Яа-яЁё]', text)) >= 100, f'{spec["number"]}: insufficient Cyrillic text')
        require(ing.number(spec['number']) in ing.number(text), f'{spec["number"]}: document number not found in selected pages')
        provisions, warnings = ing.parse(text)
        date_file = path.with_suffix('.retrieved-on')
        doc = {**spec, 'source_sha256': ing.digest(path.read_bytes()),
               'retrieved_on': date_file.read_text().strip() if date_file.exists() else None,
               'provisions': [{**p, 'first_page': spec['first_page'], 'last_page': spec['last_page']} for p in provisions],
               'reference_candidates': ing.collect_references(spec['number'], provisions),
               'warnings': [*warnings, 'Unreviewed extraction: ' + spec['review_note']]}
        data['documents'].append(doc)
        print(f'{spec["number"]}: {len(provisions)} candidates; {len(doc["warnings"])} review warnings', flush=True)
    save_new(DRAFT, data)
    print(f'Created {DRAFT}. No database changes. Attach original PDFs and JSON for review.')


def fingerprint(doc):
    # Match the Stage 02.2 fingerprint exactly, so baseline remains unchanged.
    return ing.stable(doc['provisions'], doc.get('amends'), doc.get('footnotes', []), doc.get('signature'), doc.get('reference_candidates', []), doc.get('footnote_reference_candidates', []))


def edition_id(doc):
    return ing.stable(ing.act_id(doc), doc['edition_label'], doc['source_sha256'])


def checked_plan(base, extension, manifest):
    require(base.get('reviewed') is True, 'Baseline not reviewed')
    require(extension.get('reviewed') is True and bool(extension.get('review', {}).get('scope')), 'Review the new PDFs and supply an explicit review record first')
    require(extension.get('scope') == manifest['scope'], 'Expansion scope differs from manifest')
    wanted = {ing.number(d['number']): d for d in manifest['documents']}
    docs = extension['documents']
    require(len(docs) == len(wanted) and {ing.number(d['number']) for d in docs} == set(wanted), 'Wrong expansion document set')
    for doc in docs:
        spec = wanted[ing.number(doc['number'])]
        for key in spec:
            require(doc.get(key) == spec[key], f'{doc["number"]}: manifest mismatch {key}')
        require(all('first_page' in p and 'last_page' in p for p in doc['provisions']), 'Reviewed provisions need page provenance')
    # Existing validator checks all PDF hashes and cross-batch amendment targets.
    merged = {'scope': extension['scope'], 'reviewed': True, 'documents': copy.deepcopy(base['documents'] + docs)}
    ing.verify(merged)
    old_stmts, old_passages = ing.plan(base)
    new_ids = {ing.act_id(d) for d in docs}
    statements, passages = ing.plan(merged)
    # Every statement belongs to a new source act, except structural relations
    # where parent/child IDs are sufficient. Filter by exact old query+params
    # identities ignoring the common Edition coverage field for baseline ACT.
    # Generate new-document statements with existing target resolution instead:
    old_keys = {(q, ing.stable({k:v for k,v in p.items() if k != 'coverage'})) for q,p in old_stmts}
    selected = [(q,p) for q,p in statements if (q,ing.stable({k:v for k,v in p.items() if k != 'coverage'})) not in old_keys]
    new_rows = [p for p in passages if p['act_id'] in new_ids]
    require(len(new_rows) > 0 and len({p['id'] for p in new_rows}) == len(new_rows), 'Invalid expansion passages')
    require(all(p['validity_verified'] is False for p in new_rows), 'Do not infer validity in the publication importer')
    require(len([1 for q,p in selected if q == ing.ACT]) == len(docs), 'Unexpected ACT writes')
    require(all(p['act_id'] in new_ids for q,p in selected if q in (ing.ACT, ing.PROVISION)), 'Refusing baseline graph rewrite')
    require(all(p['source'] in new_ids for q,p in selected if q == ing.AMENDS), 'Refusing baseline relationship rewrite')
    return selected, new_rows, old_passages


def auth():
    return subprocess.check_output(['docker','compose','exec','-T','neo4j','printenv','NEO4J_AUTH'], cwd=ing.ROOT, text=True).strip().replace('/', ':', 1)


def check_baseline(rows, graph_auth, base):
    for doc in base['documents']:
        r = ing.graph([('MATCH (e:Edition {id:$id}) RETURN e.import_fingerprint', {'id': edition_id(doc)})], graph_auth)[0]['data']
        require(len(r) == 1 and r[0]['row'][0] == fingerprint(doc), f'{doc["number"]}: baseline graph mismatch')
    for i in range(0,len(rows),100):
        batch = rows[i:i+100]
        result = ing.http(ing.SEARCH + '/' + ing.INDEX + '/_mget', 'POST', {'ids': [p['id'] for p in batch]})
        require(len(result['docs']) == len(batch), 'Unexpected baseline _mget response')
        for hit, expected in zip(result['docs'], batch):
            require(hit.get('found') is True and hit['_id'] == expected['id'], 'Missing baseline passage')
            actual = hit['_source']
            require({k:v for k,v in actual.items() if k!='embedding'} == expected, 'Baseline index differs; do not overwrite')
            vec = actual.get('embedding')
            require(isinstance(vec,list) and len(vec)==384 and all(type(x) in (float,int) and math.isfinite(x) for x in vec), 'Invalid baseline vector')


def apply(base, extension, manifest):
    statements, passages, old_rows = checked_plan(base, extension, manifest)
    credentials = auth()
    check_baseline(old_rows, credentials, base)
    for doc in extension['documents']:
        eid = edition_id(doc)
        fp = fingerprint(doc)
        rows = ing.graph([('MATCH (a:Act {id:$act}) OPTIONAL MATCH (a)-[:HAS_EDITION]->(e:Edition) RETURN e.id,e.import_fingerprint', {'act': ing.act_id(doc)})], credentials)[0]['data']
        require(not rows or (len(rows)==1 and rows[0]['row']==[eid,fp]), f'{doc["number"]}: conflicting existing act/edition')
        statements.append(('MATCH (e:Edition {id:$id}) SET e.import_fingerprint=$fp', {'id': eid, 'fp': fp}))
    # Check index before writing. A retry may see a partial subset of new rows.
    expected = {p['id']:p for p in old_rows+passages}
    for i in range(0,len(passages),100):
        batch = passages[i:i+100]
        result = ing.http(ing.SEARCH+'/'+ing.INDEX+'/_mget', 'POST', {'ids':[p['id'] for p in batch]})
        require(len(result['docs']) == len(batch), 'Unexpected expansion _mget response')
        for hit,p in zip(result['docs'],batch):
            require(hit['_id']==p['id'], 'Unexpected expansion passage ID')
            if hit.get('found'):
                require({k:v for k,v in hit['_source'].items() if k!='embedding'}==p, 'Existing expansion passage differs')
    # This stage is intentionally bounded to a known small corpus.
    snapshot = ing.http(ing.SEARCH+'/'+ing.INDEX+'/_search?allow_partial_search_results=false', 'POST', {'size':1000,'track_total_hits':True,'_source':False,'query':{'match_all':{}}})
    hits = snapshot['hits']
    require(snapshot.get('timed_out') is False and snapshot['_shards']['failed']==0 and hits['total']['relation']=='eq' and hits['total']['value']==len(hits['hits']), 'Incomplete index snapshot')
    require(set(h['_id'] for h in hits['hits']) <= set(expected), 'Unexpected corpus; refusing Stage 06 import')
    for i in range(0,len(passages),8):
        ing.embedding_batch(passages[i:i+8])
        print(f'New embeddings: {min(i+8,len(passages))}/{len(passages)}', flush=True)
    ing.graph(statements,credentials)
    for i in range(0,len(passages),32):
        lines=[]
        for p in passages[i:i+32]:
            lines.extend([json.dumps({'index':{'_index':ing.INDEX,'_id':p['id']}}),json.dumps(p,ensure_ascii=False,allow_nan=False)])
        r=ing.http(ing.SEARCH+'/_bulk','POST',raw=('\n'.join(lines)+'\n').encode())
        require(r.get('errors') is False and len(r.get('items',[]))==len(passages[i:i+32]), 'Index write failed after graph commit. Retry unchanged input.')
    ing.http(ing.SEARCH+'/'+ing.INDEX+'/_refresh','POST')
    count=ing.http(ing.SEARCH+'/'+ing.INDEX+'/_count')['count']
    require(count==len(expected),'Index count mismatch after import')
    print(f'Imported {len(extension["documents"])} additional acts, {len(passages)} new passages; total {count}.')
    print('Historical edition intervals remain unverified. Baseline experiment outputs are unchanged.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prepare','validate','apply'])
    args=parser.parse_args()
    if args.command=='prepare':
        prepare()
    else:
        base, extension, manifest=load(PILOT),load(REVIEWED),load(MANIFEST)
        if args.command=='validate':
            statements, rows, old=checked_plan(base,extension,manifest)
            print(f'Validated {len(statements)} new graph statements, {len(rows)} new passages; baseline {len(old)}. No database changes.')
        else:
            apply(base,extension,manifest)


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        print('FAIL:',exc,file=sys.stderr)
        sys.exit(1)
