#!/usr/bin/env python3
"""Reconstruct candidate texts of ten main-text provisions changed by 7079-U.
This profile does not publish versions or assert legal validity intervals.
Only the reviewed exact Stage 02.2 and Stage 06.1 documents are accepted.
"""
import argparse
from pathlib import Path
import sys
import ingest as ing
import expand_corpus as ext
import preview_history as hist

OUTPUT=ing.PROCESSED/'history.2026.preview.json'
EXPECTED={
    '762-П':'f7b0e4ba0fb0b5206b33a12388889e7f655190b177beeea6829d22f39b6fccd9',
    '6497-У':'faef8ec17e1871d683cc1a9c4d765b5ac7e225ed5cbed70eb43d4d4ae38934f8',
    '6104-У':'c9c5e8becd3c405ee231062ba40c927755f9245a45faec2486f295ef85fce8e9',
    '7079-У':'d8fe256adcf43ce6184150d406b042fcfc5eb9f2c2ccfd6da176c4fa4bd34eb4',
}


def require(ok,message):
    if not ok:
        raise ValueError(message)


def replace_once(text,old,new):
    require(bool(old) and text.count(old)==1, f'Expected one occurrence of {old!r}')
    return text.replace(old,new,1)


def quoted(text,prefix,suffix):
    require(text.startswith(prefix+'“') and text.endswith('”'+suffix),'Unexpected quotation boundary')
    result=text[len(prefix)+1:-len(suffix)-1]
    require(bool(result.strip()),'Empty quotation')
    return result


def pair(text,prefix,suffix):
    body=quoted(text,prefix,suffix)
    delimiter='” заменить словами “'
    require(body.count(delimiter)==1,'Ambiguous replacement instruction')
    return body.split(delimiter)


def edit_para(text,index,fn):
    paragraphs=text.split('\n')
    require(index<len(paragraphs),'Paragraph missing')
    paragraphs[index]=fn(paragraphs[index])
    return '\n'.join(paragraphs)


def build(base,extension):
    require(base.get('reviewed') is True and extension.get('reviewed') is True,'Unreviewed sources')
    all_docs=base['documents']+extension['documents']
    require(len(all_docs)==4 and {d['number']:ext.fingerprint(d) for d in all_docs}==EXPECTED,'Reviewed corpus fingerprint mismatch')
    docs={d['number']:d for d in all_docs}
    original=hist.by_path(docs['762-П'])
    amend=docs['7079-У']; changes=hist.by_path(amend)
    require(amend['amends']=='762-П' and amend['effective_on_candidate']=='2026-04-01' and 'вступает в силу с 1 апреля 2026 года.' in changes['п. 2']['text'],'Effective date mismatch')
    # 6104-U affects only appendices, and 6497-U touches different main-text
    # provisions. Neither is silently applied to the ten targets below.
    prior=hist.build_preview(base)
    results=[]
    def record(target,change,operation,new):
        path='п. '+target; old=original[path]; item=changes['п. '+change]
        require(old['text']!=new and new.startswith(target+'. '),'No change or bad provision identity: '+path)
        results.append({'act_id':ing.act_id(docs['762-П']),'path':path,
            'provision_id':ing.stable(ing.act_id(docs['762-П']),path),
            'operation':operation,'before':old['text'],'before_sha256':ing.digest(old['text'].encode()),
            'after':new,'after_sha256':ing.digest(new.encode()),
            'effective_on_candidate':'2026-04-01','validity_verified':False,
            'sources':[hist.source(docs['762-П'],old),hist.source(amend,item),hist.source(amend,changes['п. 2'])]})
    # 7079-U / 1.1: replace only the first sentence of paragraph 1 and
    # the whole fifth paragraph. The nested quotes in the latter are kept.
    parts=changes['п. 1.1']['text'].split('\n')
    require(len(parts)==4 and parts[0]=='1.1. В пункте 1.10:' and parts[2]=='абзац пятый изложить в следующей редакции:','Unexpected 1.1 instruction')
    first=quoted(parts[1],'первое предложение абзаца первого изложить в следующей редакции: ',';')
    fifth=quoted(parts[3],'','.')
    def first_sentence(paragraph):
        marker=' Указанные распоряжения'
        require(paragraph.count(marker)==1 and paragraph.startswith('1.10. Перечень и описание реквизитов') and paragraph.split(marker)[0].endswith('.'),'Unexpected first sentence')
        return '1.10. '+first+marker+paragraph.split(marker,1)[1]
    t=edit_para(original['п. 1.10']['text'],0,first_sentence)
    def fifth_paragraph(paragraph):
        require(paragraph.startswith('Перечень и описание реквизитов распоряжения, являющегося банковским ордером'),'Wrong fifth paragraph')
        return fifth
    t=edit_para(t,4,fifth_paragraph)
    record('1.10','1.1','replace_sentence_and_paragraph',t)
    # 7079-U / 1.2: explicitly delimited replacements in two paragraphs.
    parts=changes['п. 1.2']['text'].split('\n')
    require(len(parts)==3 and parts[0]=='1.2. В пункте 1.11:','Unexpected 1.2 instruction')
    old,new=pair(parts[1],'в первом предложении абзаца первого слова ',';')
    t=edit_para(original['п. 1.11']['text'],0,lambda p:replace_once(p,old,new))
    old,new=pair(parts[2],'в абзаце втором слова ','.')
    t=edit_para(t,1,lambda p:replace_once(p,old,new))
    record('1.11','1.2','replace_words',t)
    # 7079-U / 1.3: entire provision replacement, with nested quotes.
    text=quoted(changes['п. 1.3']['text'],'1.3. Пункт 1.12 изложить в следующей редакции:\n','.')
    record('1.12','1.3','replace',text)
    # 7079-U / 1.4: both, and only, the first two paragraphs.
    old,new=pair(changes['п. 1.4']['text'],'1.4. В абзацах первом и втором пункта 1.14 слова ','.')
    t=original['п. 1.14']['text']
    for i in [0,1]:
        t=edit_para(t,i,lambda p:replace_once(p,old,new))
    record('1.14','1.4','replace_words',t)
    # 7079-U / 1.5: unique phrase in the second sentence of paragraph 1.
    require(changes['п. 1.5']['text']=='1.5. Второе предложение пункта 1.20 после слов “предусмотренные договором реквизиты” дополнить словом “перевода”.','Unexpected 1.5 instruction')
    def insert_word(p):
        require(p.count('В реестре указываются')==1,'Second sentence anchor missing')
        start,second=p.split('В реестре указываются',1)
        require(start.endswith('. '),'Unexpected sentence boundary')
        return start+'В реестре указываются'+replace_once(second,'предусмотренные договором реквизиты','предусмотренные договором реквизиты перевода')
    record('1.20','1.5','insert_word',edit_para(original['п. 1.20']['text'],0,insert_word))
    payload=quoted(changes['п. 1.6']['text'],'1.6. Пункт 2.6 дополнить абзацем следующего содержания:\n','.')
    record('2.6','1.6','append',original['п. 2.6']['text']+'\n'+payload)
    old,new=pair(changes['п. 1.7']['text'],'1.7. В абзаце третьем пункта 5.6, пунктах 5.8, 7.8 и 9.2 слова ','.')
    for target,index in [('5.6',2),('5.8',0),('7.8',0),('9.2',0)]:
        record(target,'1.7','replace_words',edit_para(original['п. '+target]['text'],index,lambda p:replace_once(p,old,new)))
    return {'scope':'main_text_762_P_candidate_changes_2023_2026', 'reviewed':False,'validity_verified':False,
        'limitations':'13 candidate changed provisions; not a consolidated act. 6104-U and 7079-U appendix amendments excluded. No interval of legal validity established; do not import these candidates into passages-v1.',
        'changes_2023':prior['changes'],'changes_2026':results}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=OUTPUT)
    args=parser.parse_args()
    base,extension,manifest=ext.load(ext.PILOT),ext.load(ext.REVIEWED),ext.load(ext.MANIFEST)
    ext.checked_plan(base,extension,manifest)  # checks all original PDF hashes
    data=build(base,extension)
    ext.save_new(args.output,data)
    for item in data['changes_2026']:
        print(f'{item["path"]}: {item["operation"]}; {len(item["before"])} -> {len(item["after"])} characters')
    print(f'Created {args.output}: 3 candidates for 2023, 10 for 2026. No database changes.')

if __name__=='__main__':
    try: main()
    except Exception as exc:
        print('FAIL:',exc,file=sys.stderr);sys.exit(1)
