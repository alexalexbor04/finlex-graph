#!/usr/bin/env python3
"""Reconstruct candidate provision texts from explicit amendment operations.
No database writes or legal validity assertion. The resulting evidence can be
reviewed independently before publishing historical versions.
"""
import argparse
import json
import re
import sys
from pathlib import Path
import ingest as ing

PILOT=ing.PROCESSED/'pilot.reviewed.json'
OUTPUT=ing.PROCESSED/'history.preview.json'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def by_path(doc):
    items={p['path']:p for p in doc['provisions']}
    require(len(items)==len(doc['provisions']), 'Duplicate provision paths')
    return items


def source(doc, item):
    return {'act_number':doc['number'],'path':item['path'],
            'source_sha256':doc['source_sha256'],
            'url':doc['url']+'#page='+str(item['first_page']),
            'first_page':item['first_page'],'last_page':item['last_page'],
            'text_sha256':ing.digest(item['text'].encode())}


def quote_payload(text, expected_prefix):
    require(text.startswith(expected_prefix+'\n'), 'Amendment wording differs: '+expected_prefix)
    rest=text[len(expected_prefix)+1:]
    require(rest.startswith('“') and rest.endswith('”.') and rest.count('“')==1 and rest.count('”')==1, 'Expected one explicitly quoted replacement')
    value=rest[1:-2]
    require(bool(value.strip()), 'Empty amendment payload')
    return value


def apply_operation(old, operation, payload, expected_hash=None):
    """Strict, deterministic operations; never guess structural identities."""
    if operation=='add':
        require(old is None,'Cannot add an existing provision')
        require(bool(payload.strip()),'Empty addition')
        return payload
    require(isinstance(old,str) and ing.digest(old.encode())==expected_hash,'Base provision text/hash mismatch')
    if operation=='append':
        require(bool(payload.strip()),'Empty addition')
        # Do not silently change punctuation in source text.
        return old+'\n'+payload
    if operation=='replace':
        require(bool(payload.strip()),'Empty replacement')
        return payload
    if operation=='delete':
        require(payload=='','Delete must not contain replacement text')
        return None
    raise ValueError('Unsupported operation')


def build_preview(data):
    require(data.get('reviewed') is True,'Unreviewed source corpus')
    docs={d['number']:d for d in data['documents']}
    base,am=docs['762-П'],docs['6497-У']
    require(base['source_sha256']=='9d2c360fd8135120fcbdb825f5ed28aa246b7370e6f3977d57f8ab0448c25143' and am['source_sha256']=='97cfa493c1d638e8fa1b055a4f22fb32445564e951a505c2142a21f58ade6097','This review profile applies only to original verified PDFs')
    require(am['amends']==base['number'],'Wrong amendment target')
    original, changes=by_path(base),by_path(am)
    require('со дня его официального опубликования' in changes['п. 2']['text'] and am['published_on']=='2023-08-11','Effective date evidence mismatch')
    ops=[('п. 1.1¹','п. 1.1','add','1.1. Дополнить пунктом 1.1¹ следующего содержания:'),
         ('п. 1.3','п. 1.2','append','1.2. Пункт 1.3 дополнить абзацами следующего содержания:'),
         ('п. 1.4','п. 1.3','append','1.3. Пункт 1.4 дополнить абзацем следующего содержания:')]
    results=[]
    for target,change_path,operation,prefix in ops:
        old=original.get(target)
        change=changes[change_path]
        payload=quote_payload(change['text'],prefix)
        old_text=old['text'] if old else None
        old_hash=ing.digest(old_text.encode()) if old else None
        text=apply_operation(old_text,operation,payload,old_hash)
        require(text.startswith(target.removeprefix('п. ')+'. '),'Reconstructed path/text mismatch')
        sources=([source(base,old)] if old else [])+[source(am,change),source(am,changes['п. 2'])]
        results.append({'act_id':ing.act_id(base),'path':target,'provision_id':ing.stable(ing.act_id(base),target),
                        'operation':operation,'before':old_text,'before_sha256':old_hash,'after':text,'after_sha256':ing.digest(text.encode()),
                        'effective_on_candidate':am['published_on'],'validity_verified':False,
                        'sources':sources,'review_note':'Сверить текст и пунктуацию с редакцией после 6497-У; проверить промежуточный 6104-У и последующие изменения.'})
    return {'scope':'three_provisions_candidate_after_6497_U','reviewed':False,
            'validity_verified':False,'limitations':'Only explicit 6497-U changes, not a consolidated act. No verified date intervals. 6104-U and 7079-U must be reviewed separately.',
            'changes':results}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,default=OUTPUT)
    args=p.parse_args()
    data=json.loads(PILOT.read_text(encoding='utf-8'))
    ing.verify(data)
    result=build_preview(data)
    with args.output.open('x',encoding='utf-8') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    for row in result['changes']:
        print(f'{row["path"]}: {row["operation"]}; candidate start {row["effective_on_candidate"]}; {len(row["after"])} characters')
    print(f'Created {args.output}. Candidate versions only. No database changes.')


if __name__=='__main__':
    try: main()
    except Exception as exc:
        print('FAIL:',exc,file=sys.stderr);sys.exit(1)
