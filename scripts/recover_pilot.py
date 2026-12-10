#!/usr/bin/env python3
"""Reproduce the geometry-aware extraction for the two historical pilot PDFs.
Requires PyMuPDF (optional; not required for importing the reviewed bundle).
Output is always unreviewed and never replaces pilot.json.
"""
import argparse
import json, re, hashlib, unicodedata, difflib
from pathlib import Path
import fitz
import ingest as ing
super_digits=str.maketrans('0123456789','⁰¹²³⁴⁵⁶⁷⁸⁹')

def line_text(line):
    return ''.join(s['text'].translate(super_digits) if s['flags']&1 else s['text'] for s in line['spans']).replace('\u00a0',' ').replace('\u202f',' ').strip()

def append_line(text, line, para=False):
    if not text: return line
    if text.endswith('\u00ad'):
        return text[:-1]+line
    if text.endswith('-') and not para and re.match(r'[а-яё]',line):
        return text+line
    return text+ ('\n' if para else ' ') + line

def extract(doc):
    pdf=ing.RAW/doc['file']; assert hashlib.sha256(pdf.read_bytes()).hexdigest()==doc['source_sha256']
    d=fitz.open(pdf); items=[]; foot=[]; sig=''; text=''; path='preamble'; start=doc['first_page']; end=start
    for pg in range(doc['first_page'],doc['last_page']+1):
        for b in d[pg-1].get_text('dict')['blocks']:
            if b['type']!=0 or b['bbox'][1]<80: continue
            lines=b['lines']; joined=''; texts=[line_text(l) for l in lines]
            if texts==['Официальные документы']: continue
            if texts[0].startswith('Председатель') and 'Набиуллина' in ' '.join(texts):
                sig=' '.join(' '.join(texts).split()); continue
            if b['bbox'][1]>740 and (texts[0].startswith('* Официально опубликовано') or (doc['number']=='6497-У' and texts[0].startswith('1 Зарегистрировано'))):
                for l in texts: joined=append_line(joined,l)
                foot.append({'page':pg,'text':joined}); continue
            for l,lt in zip(lines,texts):
                if not lt: continue
                lt=lt[:-1].replace('\u00ad','')+lt[-1]
                if '\u00ad' in lt[:-1]: print('internal soft hyphen',pg,repr(lt))
                m=ing.CHAPTER.match(lt); p=ing.POINT.match(lt)
                nextpath=f'Глава {m[1]}' if m else f'п. {p[1]}' if p else None
                if nextpath:
                    assert not text.endswith('\u00ad'), (path,lt)
                    if text: items.append({'path':path,'text':text.strip(),'first_page':start,'last_page':end})
                    path=nextpath; start=pg; text=''
                # paragraph indentation relative to the two standard column margins
                x=l['bbox'][0]; col=56.69 if x<295 else 308.98
                para=(x-col>9) and path!='preamble' and bool(text)
                # chapter headings are one unit regardless of indentation
                if path.startswith('Глава '):para=False
                text=append_line(text,lt,para=para)
                end=pg
    if text:items.append({'path':path,'text':text.strip(),'first_page':start,'last_page':end})
    for i in items:
        assert '\u00ad' not in i['text'], (i['path'], repr(i['text']))
        i['text']=re.sub(r'[\t ]+',' ',i['text'])
    return items, sorted(foot,key=lambda x:x['text'].startswith('*')), sig

def canon(t):
    t=unicodedata.normalize('NFKC',t)
    t=re.sub(r'\s+','',t)
    t=re.sub(r'[-‐‑]','',t)
    return t

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('draft', type=Path, help='Original Poppler draft or its backup')
    args=p.parse_args()
    old=json.loads(args.draft.read_text(encoding='utf-8'))
    if old.get('reviewed') is not False:
        raise ValueError('Provide the unreviewed draft')
    expected={
        '762-П': '9d2c360fd8135120fcbdb825f5ed28aa246b7370e6f3977d57f8ab0448c25143',
        '6497-У': '97cfa493c1d638e8fa1b055a4f22fb32445564e951a505c2142a21f58ade6097',
    }
    if {d['number']:d['source_sha256'] for d in old['documents']} != expected:
        raise ValueError('This recovery profile applies only to the two exact pilot PDF hashes')
    for doc in old['documents']:
        items,foot,sig=extract(doc)
        before=doc['provisions']
        if [x['path'] for x in items]!=[x['path'] for x in before]:
            raise ValueError('Structural paths differ; manual review required')
        for p,q in zip(items,before):
            if canon(p['text'])!=canon(q['text']):
                print(f"Review textual differences: {doc['number']} / {p['path']}")
        doc.update(provisions=items,footnotes=foot,signature=sig,
                   reference_candidates=ing.collect_references(doc['number'],items),
                   footnote_reference_candidates=[{'page':n['page'],'number':r['number'],'surface':r['surface']}
                       for n in foot for r in ing.collect_references(doc['number'],[{'path':'footnote','text':n['text']}])])
    old['reviewed']=False
    out=ing.PROCESSED/'pilot.recovered.json'
    with out.open('x',encoding='utf-8') as f:
        json.dump(old,f,ensure_ascii=False,indent=2)
        f.write('\n')
    print(f'Created {out}; review before any import.')

if __name__=='__main__':
    main()
