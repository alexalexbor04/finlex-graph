#!/usr/bin/env python3
"""Reproducible extraction from exact Stage 08 thematic PDF snapshots; no database writes.
Requires PyMuPDF only when regenerating the reviewed JSON. The distributed JSON is ready for validation.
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
from recover_expansion import SUPERSCRIPT, read_ranges

HASHES={
 '5286-У':'1cbaeed3e05aecb7d4c0150f9b0aa496b9395f4e7ab1ccf295aa22a903962364',
 '2945-У':'34bf412fd7b3645d6a23d754401b60505c72a22b2a946ada6a4a7028b3a34f80',
 '499-П':'62c24e1e8a5145c48d7002b8c6c47b95253d7c53f5d9bc4e1af72f06b8ef4d3c'}
MARK=re.compile(r'^(\d+(?:\.\d+)*)\.\s+')
CHAPTER=re.compile(r'^Глава\s+(\d+)\.')

def text_line(l):
    spans=l['spans']; size=max(s['size'] for s in spans); baseline=max(s['origin'][1] for s in spans)
    t=''.join(s['text'].translate(SUPERSCRIPT) if (s['flags']&1 or (s['text'].strip().isdigit() and s['size']<.75*size and s['origin'][1]<baseline-1)) else s['text'] for s in spans)
    return re.sub(r'[\t \u00a0\u202f]+',' ',t).strip(' \r\n\t')

def blocks(pdf,pg,lo,hi):
    bs=pdf[pg-1].get_text('dict')['blocks'];assert hi<len(bs)
    return [(pg,l['bbox'][0],text_line(l)) for b in bs[lo:hi+1] if b['type']==0 for l in b['lines'] if text_line(l)]

def assemble(lines, para=False):
    out=''
    for pg,x,t in lines:
        if not t:continue
        # Line-end hyphens in these exact publications were reviewed. Keep
        # lexical compounds and number suffixes; retain interior hyphens.
        if out.endswith(('\u00ad','\x1d','-','=')) and re.match(r'[А-Яа-яЁё]',t):
            prev=out[:-1].rsplit(' ',1)[-1].rsplit('\n',1)[-1]
            keep=prev.lower() in {'интернет','какой'} or prev.isdigit()
            out=out[:-1]+('-' if keep else '')+t
        else:
            # Paragraph starts are indented relative to the column, not to the page.
            indented=(para=='old' and (120<=x<135 or 345<=x<365)) or (para is True and (70<=x<90 or 315<=x<330))
            out+= ('\n' if indented else ' ') + t if out else t
    return out.replace('\x1d','-').replace('\u00ad','').replace('383=П','383-П').strip()

def item(path,lines,para=True):
    return {'path':path,'text':assemble(lines,para),'first_page':lines[0][0],'last_page':lines[-1][0]}

def split(lines,prefix='',initial='preamble',chapters=False,para=True):
    rows=[]; buf=[]; path=initial
    for pg,x,t in lines:
        m=MARK.match(t); c=CHAPTER.match(t) if chapters else None
        if m or c:
            if buf:rows.append(item(path,buf,para))
            path=prefix+'п. '+m[1] if m else 'Глава '+c[1];buf=[]
        buf.append((pg,x,t))
    if buf:rows.append(item(path,buf,para))
    return rows

def main5286(pdf):
    specs=[('preamble',3,6),('п. 1',7,10),('п. 2',11,11),('п. 3',12,12),('п. 4',13,13),('п. 5',14,14)]
    rows=[{'path':p,'text':read_ranges(pdf,[(37,a,b)],paragraphs=p!='preamble'),'first_page':37,'last_page':37} for p,a,b in specs]
    return rows,[{'page':37,'text':read_ranges(pdf,[(37,16,16)],paragraphs=False)}],read_ranges(pdf,[(37,15,15)],paragraphs=False), 'Основной текст целиком; PDF страница 37. Страница 38 относится к другому акту.'

def main2945(pdf):
    rows=split(blocks(pdf,39,1,4)+blocks(pdf,40,1,2),para='old')
    rows.append(item('Приложение 1',blocks(pdf,41,11,12),False))
    # Each table row is one block. The three columns have disjoint x coordinates.
    for pg,lo,hi,cut1,cut2 in [(41,3,10,140,225),(42,2,8,110,193),(43,2,6,140,225)]:
        for b in range(lo,hi+1):
            ls=blocks(pdf,pg,b,b)
            number=assemble([l for l in ls if l[1]<cut1]);name=assemble([l for l in ls if cut1<=l[1]<cut2]);value=assemble([l for l in ls if l[1]>=cut2])
            if not re.fullmatch(r'\d+[а-я]?',number) or not name or not value:raise ValueError((pg,b,number,name,value))
            rows.append({'path':'Приложение 1 / реквизит '+number,'text':number+'. '+name+'\n'+value,'first_page':pg,'last_page':pg})
    for b in range(8,12):rows.append(item('Приложение 1 / примечание '+str(b-7),blocks(pdf,43,b,b)))
    return rows,[],assemble(blocks(pdf,40,3,3)), 'Основной текст, приложение 1 (таблица реквизитов и примечания). Графические формы приложений 2 и 3 доступны в PDF на страницах 44–45, не индексируются.'

def main499(pdf):
    ls=[]
    for pg,lo,hi in [(49,3,8),(50,2,3),(51,2,5),(52,2,5),(53,2,9),(54,2,3)]:ls+=blocks(pdf,pg,lo,hi)
    rows=split(ls,chapters=True)
    for app,ranges in [(1,[(55,2,5),(56,2,3)]),(2,[(57,2,5),(58,2,3)]),(3,[(59,2,4)])]:
        ls=[]
        for pg,lo,hi in ranges:ls+=blocks(pdf,pg,lo,hi)
        rows+=split(ls,prefix=f'Приложение {app} / ',initial=f'Приложение {app}')
    foot=[{'page':pg,'text':assemble(blocks(pdf,pg,b,b))} for pg,b in [(51,6),(58,4)]]
    return rows,foot,assemble(blocks(pdf,54,4,6)), 'Основной текст и три текстовых приложения первоначальной публикации; публикационные сноски отделены. Последующие изменения не консолидированы.'

EXTRACT={'5286-У':main5286,'2945-У':main2945,'499-П':main499}

def recover(draft):
    result=copy.deepcopy(draft)
    ext.require(len(result['documents'])==3 and {d['number'] for d in result['documents']}==set(HASHES),'Unexpected document set')
    for d in result['documents']:
        p=ing.source_path(d);n=d['number'];ext.require(ing.digest(p.read_bytes())==d['source_sha256']==HASHES[n],'Source hash mismatch')
        with fitz.open(p) as pdf:rows,foot,sig,coverage=EXTRACT[n](pdf)
        ext.require(len({r['path'] for r in rows})==len(rows),'Duplicate path')
        d.pop('pages',None)
        d.update(provisions=rows,footnotes=foot,signature=sig,coverage_note=coverage,warnings=[],reference_candidates=ing.collect_references(n,rows),footnote_reference_candidates=[])
    result['reviewed']=False;result.pop('review',None);return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--input',type=Path,default=ing.PROCESSED/'thematic.candidates.json');p.add_argument('--output',type=Path,default=ing.PROCESSED/'thematic.recovered.json');a=p.parse_args();ext.save_new(a.output,recover(ext.load(a.input)));print(a.output)
