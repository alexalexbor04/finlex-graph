#!/usr/bin/env python3
"""Download candidate thematic publications. Never write to Neo4j or OpenSearch."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import ingest as ing
import expand_corpus as ext

MANIFEST=ing.ROOT/'data/thematic-sources.json'
OUTPUT=ing.PROCESSED/'thematic.candidates.json'


def extract(doc,path):
    pages=[]
    for i in range(doc['first_page'],doc['last_page']+1):
        text=subprocess.check_output(['pdftotext','-f',str(i),'-l',str(i),'-enc','UTF-8',str(path),'-'],text=True)
        pages.append({'page':i,'text':text})
    combined='\n'.join(p['text'] for p in pages)
    provisions,warnings=ing.parse(combined)
    if len(re.findall('[А-Яа-яЁё]',combined))<100:warnings.append('Insufficient Cyrillic text: PDF text layer needs manual review')
    if ing.number(doc['number']) not in ing.number(combined):warnings.append('Number not found in extraction: page or encoding needs review')
    return pages,provisions,warnings


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=['prepare']);parser.add_argument('--number',action='append',help='Optional subset of source numbers');args=parser.parse_args()
    spec=ext.load(MANIFEST);wanted=set(args.number or [d['number'] for d in spec['documents']]);ext.require(wanted<={d['number'] for d in spec['documents']},'Unknown source number')
    ing.RAW.mkdir(parents=True,exist_ok=True);ing.PROCESSED.mkdir(parents=True,exist_ok=True)
    # Resume failed download/extraction; previous successful documents preserved.
    data=ext.load(OUTPUT) if OUTPUT.exists() else {'scope':spec['scope'],'reviewed':False,'documents':[]}
    ext.require(data.get('scope')==spec['scope'] and data.get('reviewed') is False,'Refusing to overwrite reviewed or unrelated file')
    existing={d['number']:d for d in data['documents']};ext.require(len(existing)==len(data['documents']),'Duplicate candidate')
    failures=[]
    for doc in spec['documents']:
        if doc['number'] not in wanted:continue
        try:
            path=ing.download(doc);sha=ing.digest(path.read_bytes());old=existing.get(doc['number'])
            if old:
                ext.require(old['source_sha256']==sha and all(old.get(k)==v for k,v in doc.items()),'Existing candidate differs; preserve it before rerunning')
                print(f'{doc["number"]}: existing candidate retained');continue
            pages,provisions,warnings=extract(doc,path)
            date_file=path.with_suffix('.retrieved-on')
            out={**doc,'source_sha256':sha,'retrieved_on':date_file.read_text().strip() if date_file.exists() else None,'pages':pages,'provisions':provisions,'reference_candidates':ing.collect_references(doc['number'],provisions),'warnings':[ *warnings,'Manual review required: '+doc['review_note']]}
            data['documents'].append(out);tmp=OUTPUT.with_suffix('.json.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');tmp.replace(OUTPUT)
            print(f'{doc["number"]}: {len(pages)} pages; {len(provisions)} candidates; {len(out["warnings"])} review warnings',flush=True)
        except Exception as exc:
            failures.append(doc['number']);print(f'{doc["number"]}: FAIL: {exc}',file=sys.stderr)
    print(f'{OUTPUT}: {len(data["documents"])} candidate documents. No database changes.')
    if failures:raise ValueError('Retry failed sources: '+', '.join(failures))

if __name__=='__main__':
    try:main()
    except Exception as exc:print('FAIL:',exc,file=sys.stderr);sys.exit(1)
