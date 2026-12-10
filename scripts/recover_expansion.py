#!/usr/bin/env python3
"""Reproduce the geometry-aware review of the two exact Stage 06 PDFs.
Optional PyMuPDF dependency is only needed to reproduce the extraction.
The reviewed JSON supplied in the patch is directly usable by expand_corpus.py.
"""
import argparse
import copy
import json
from pathlib import Path
import re
import sys
import fitz
import ingest as ing
import expand_corpus as ext

# PDF file pages (1-based), not printed issue page numbers. Block indices
# refer to PyMuPDF text dictionaries of these exact PDFs; all four pages
# were inspected visually. Quoted new footnotes in 6104-U are part of the
# amendment instructions, not publication apparatus, and are retained.
PROFILES = {
    '6104-У': {
        'sha': '1e06a20093ea63ca2ab830b321f2d79e023d693bb24a8080a011b493a7cdbafb',
        'items': [('preamble', [(57,2,5)]), ('п. 1', [(57,6,6)]),
                  ('п. 1.1', [(57,7,17),(58,2,3)]), ('п. 1.2', [(58,4,11)]),
                  ('п. 2', [(58,12,12)])],
        'foot': [(57,18,23),(58,14,14)], 'signature': (58,13,13),
        'effective': '2022-05-01', 'effective_phrase': 'вступает в силу с 1 мая 2022 года.',
        'publication_phrase': '26.04.2022.'},
    '7079-У': {
        'sha': '8c224747b51e6935ad570a24e1f8e714a525fa68c2e33b14c97b804f7c240a0b',
        'items': [('preamble',[(31,2,5)]),('п. 1',[(31,6,6)]),('п. 1.1',[(31,7,9)]),
                  ('п. 1.2',[(31,10,11)]),('п. 1.3',[(31,12,14),(32,2,2)]),
                  ('п. 1.4',[(32,3,3)]),('п. 1.5',[(32,4,4)]),('п. 1.6',[(32,5,6)]),
                  ('п. 1.7',[(32,7,7)]),('п. 1.8',[(32,8,14)]),('п. 1.9',[(32,15,16)]),
                  ('п. 1.10',[(32,17,17)]),('п. 1.11',[(32,18,18)]),('п. 2',[(32,19,19)])],
        'foot': [(31,15,15),(32,21,21)], 'signature': (32,20,20),
        'effective': '2026-04-01', 'effective_phrase': 'вступает в силу с 1 апреля 2026 года.',
        'publication_phrase': '15.09.2025.'}
}
SUPERSCRIPT = str.maketrans('0123456789','⁰¹²³⁴⁵⁶⁷⁸⁹')


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def line_text(line):
    # Some leading footnote indices have no superscript flag, but are
    # visibly raised and smaller than their adjacent body spans.
    spans = line['spans']
    body_size = max(s['size'] for s in spans)
    baseline = max(s['origin'][1] for s in spans)
    value = ''.join(s['text'].translate(SUPERSCRIPT) if (s['flags'] & 1 or
                    (s['text'].strip().isdigit() and s['size'] < .75*body_size and s['origin'][1] < baseline-1))
                    else s['text'] for s in spans)
    value = value.replace('\u00a0',' ').replace('\u202f',' ')
    value = re.sub(r'[\t ]+', ' ', value).strip()
    return value[:-1].replace('\u00ad','')+value[-1:] if value else ''


def read_ranges(pdf, ranges, *, paragraphs=True):
    text = ''
    for pg, first, last in ranges:
        blocks = pdf[pg-1].get_text('dict')['blocks']
        require(last < len(blocks), 'Block layout differs; review required')
        for b in blocks[first:last+1]:
            require(b['type']==0 and b['bbox'][1]>80, 'Unexpected block in review profile')
            for line in b['lines']:
                value=line_text(line)
                if not value:
                    continue
                x=line['bbox'][0]
                col=56.69 if x<295 else 308.98
                para=paragraphs and x-col>9 and bool(text)
                if text.endswith('\u00ad'):
                    text=text[:-1]+value
                elif not text:
                    text=value
                else:
                    text+= ('\n' if para else ' ')+value
    require(text and '\u00ad' not in text, 'Incomplete text or dangling discretionary hyphen')
    return text


def references(num, items):
    out=ing.collect_references(num, items)
    # The source uses Roman I in the number of the banking law. Keep the
    # original surface but resolve this particular historical notation.
    for item in items:
        for m in re.finditer(r'№\s*395[\u2010\u2011-]I(?!\w)',item['text']):
            out.append({'path':item['path'],'number':'395-1','surface':m.group()})
    return out


def recover(draft):
    result=copy.deepcopy(draft)
    require({d['number'] for d in result['documents']} == set(PROFILES) and len(result['documents'])==2,'Unexpected corpus')
    for doc in result['documents']:
        profile=PROFILES[doc['number']]
        path=ing.source_path(doc)
        require(ing.digest(path.read_bytes())==doc['source_sha256']==profile['sha'], 'Source hash mismatch')
        with fitz.open(path) as pdf:
            items=[]
            for name,ranges in profile['items']:
                text=read_ranges(pdf,ranges,paragraphs=name!='preamble')
                if name!='preamble':
                    require(text.startswith(name[3:]+'. '),f'Incorrect provision boundary {name}')
                items.append({'path':name,'text':text,'first_page':ranges[0][0],'last_page':ranges[-1][0]})
            footnotes=[{'page':pg,'text':read_ranges(pdf,[(pg,i,i)],paragraphs=False)}
                       for pg,lo,hi in profile['foot'] for i in range(lo,hi+1)]
            signature=read_ranges(pdf,[profile['signature']],paragraphs=False)
        require(profile['effective_phrase'] in items[-1]['text'],'Effective date mismatch')
        require(profile['publication_phrase'] in footnotes[-1]['text'],'Publication date mismatch')
        require(doc['effective_on_candidate']==profile['effective'],'Manifest date mismatch')
        doc.update(provisions=items,footnotes=footnotes,signature=signature,
                   reference_candidates=references(doc['number'],items),
                   footnote_reference_candidates=[{'page':note['page'],'number':r['number'],'surface':r['surface']}
                       for note in footnotes for r in references(doc['number'],[{'path':'footnote','text':note['text']}])],warnings=[])
    # A regenerated file is deliberately not approved automatically.
    result['reviewed']=False
    result.pop('review',None)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,default=ext.DRAFT)
    p.add_argument('--output',type=Path,default=ing.PROCESSED/'expansion.recovered.json')
    args=p.parse_args()
    data=recover(ext.load(args.input))
    ext.save_new(args.output,data)
    print(f'Created {args.output}; regenerated extraction is unreviewed.')

if __name__=='__main__':
    try: main()
    except Exception as exc:
        print('FAIL:',exc,file=sys.stderr);sys.exit(1)
