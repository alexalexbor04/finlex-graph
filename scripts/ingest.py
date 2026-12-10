#!/usr/bin/env python3
"""Staged, reviewable import into the existing FinLex graph/index (stdlib only)."""
import argparse
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.request
import urllib.error
import base64
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / 'data/raw'
PROCESSED = ROOT / 'data/processed'
MANIFEST = ROOT / 'data/pilot-sources.json'
DRAFT = PROCESSED / 'pilot.json'
INDEX = 'passages-v1'
ML = 'http://127.0.0.1:8000'
GRAPH = 'http://127.0.0.1:7474'
SEARCH = 'http://127.0.0.1:9200'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stable(*parts):
    return digest(json.dumps(parts, ensure_ascii=False, separators=(',', ':')).encode())


def number(value):
    value = unicodedata.normalize('NFKC', value.replace('№', '')).upper()
    return re.sub(r'\s+', '', value).translate(str.maketrans({c: '-' for c in '\u2010\u2011\u2012\u2013\u2014\u2212'}))


def normalize(text):
    text = text.replace('\r\n', '\n')
    # Repair only explicitly marked discretionary line breaks. Ordinary
    # hyphens and ambiguous splits must be reviewed against the PDF.
    text = re.sub(r'(?<=[А-Яа-яЁё])(?:\u00ad|\u0002)[ \t]*\n[ \t]*(?=[А-Яа-яЁё])', '', text)
    return text.replace('\u00a0', ' ').replace('\u202f', ' ').replace('\u00ad', '').replace('\u0002', '')


# Conservative candidates; never claim extraction is verified without review.
ARTICLE = re.compile(r'^\s*Статья\s+(\d+(?:\.\d+)*)(?:\.|\s|$)', re.I)
CHAPTER = re.compile(r'^\s*Глава\s+(\d+(?:\.\d+)*)(?:\.|\s|$)', re.I)
POINT = re.compile(r'^\s*(\d+(?:\.\d+)*)(?:\.)\s+\S')
REFERENCE = re.compile(r'№\s*(\d+[-\u2010\u2011\u2012\u2013\u2014\u2212](?:[А-ЯЁ]{1,4}|\d+))(?![А-Яа-яЁё0-9])', re.I)
HEADER = re.compile(r'^\s*(?:\d+\s+)?(?:Вестник Банка России|Официальные документы)(?:\s+\d+)?\s*$', re.I)
ISSUE = re.compile(r'^\s*№\s*\d+\s*\(\d+\).*$', re.I)


def parse(text):
    """Split on explicit line-start markers; preserve lines, flag duplicate paths."""
    results = []
    path, lines, article, chapter = 'preamble', [], None, None
    seen = set()
    warnings = []

    def flush():
        content = '\n'.join(lines).strip()
        if not content:
            return
        if path in seen:
            warnings.append(f'Duplicate path: {path}; review and fix before import')
        seen.add(path)
        results.append({'path': path, 'text': content})

    for line in normalize(text).splitlines():
        if HEADER.fullmatch(line) or ISSUE.fullmatch(line) or re.fullmatch(r'\s*\d+\s*', line):
            continue
        a, c, p = ARTICLE.match(line), CHAPTER.match(line), POINT.match(line)
        new = None
        if a:
            article = a[1]
            new = f'Статья {article}'
        elif c:
            chapter = c[1]
            article = None
            new = f'Глава {chapter}'
        elif p:
            n = p[1]
            new = f'Статья {article} / п. {n}' if article else f'п. {n}'
        if new:
            flush()
            path, lines = new, []
        lines.append(line)
    flush()
    if not any(item['path'] != 'preamble' for item in results):
        warnings.append('No numbered provisions found; check PDF text layer and reading order')
    return results, warnings


def chunks(text, max_chars=500):
    """Conservative character budget, no lost text except whitespace at split."""
    left = ' '.join(text.split())
    while left:
        if len(left) <= max_chars:
            yield left
            return
        at = left.rfind(' ', 0, max_chars + 1)
        if at <= 0:
            at = max_chars
        yield left[:at]
        left = left[at:].lstrip()


def source_path(doc):
    name = doc['file']
    if Path(name).name != name or not name.endswith('.pdf'):
        raise ValueError(f'Unsafe source filename: {name}')
    return RAW / name


def download(doc):
    path = source_path(doc)
    if path.exists():
        if not path.read_bytes().startswith(b'%PDF-'):
            raise ValueError(f'Not a PDF: {path}')
        return path
    request = urllib.request.Request(doc['url'], headers={'User-Agent': 'FinLexGraph/0.2 (academic research)'})
    with urllib.request.urlopen(request, timeout=90) as response:
        data = response.read(64 * 1024 * 1024 + 1)
    if not data.startswith(b'%PDF-') or len(data) > 64 * 1024 * 1024:
        raise ValueError('Invalid or oversized PDF response')
    path.write_bytes(data)
    path.with_suffix('.retrieved-on').write_text(dt.date.today().isoformat(), encoding='utf-8')
    return path


def collect_references(source_number, provisions):
    # Keep occurrences for review; do not turn candidates into graph edges.
    return [{'path': item['path'], 'number': number(m.group(1)), 'surface': m.group(0)}
            for item in provisions for m in REFERENCE.finditer(item['text'])
            if number(m.group(1)) != number(source_number)]


def refresh_references():
    original = DRAFT.read_bytes()
    data = json.loads(original)
    if data.get('reviewed') is not False:
        raise ValueError('Refusing to edit a reviewed or invalid draft')
    changed = False
    for doc in data['documents']:
        old = doc['reference_candidates']
        new = collect_references(doc['number'], doc['provisions'])
        changed |= old != new
        doc['reference_candidates'] = new
        print(f'{doc["number"]}: {len(old)} -> {len(new)} reference occurrences; {len(set(x["number"] for x in new))} distinct numbers')
    if changed:
        backup = DRAFT.with_name('pilot.before-reference-fix.json')
        if backup.exists():
            raise ValueError(f'Backup already exists: {backup}; preserve it before refreshing again')
        backup.write_bytes(original)
        tmp = DRAFT.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        tmp.replace(DRAFT)
        print(f'Backup: {backup}')
    print('Reference candidates refreshed; provision text unchanged; reviewed=false. No database changes.')


def prepare():
    RAW.mkdir(parents=True, exist_ok=True)
    PROCESSED.mkdir(parents=True, exist_ok=True)
    if DRAFT.exists():
        raise ValueError(f'{DRAFT} already exists; preserve your edits, or rename it before re-preparing')
    manifest = json.loads(MANIFEST.read_text())
    out = {'scope': manifest['scope'], 'reviewed': False, 'documents': []}
    for doc in manifest['documents']:
        pdf = download(doc)
        text_path = PROCESSED / (pdf.stem + '.txt')
        subprocess.run(['pdftotext', '-f', str(doc['first_page']), '-l', str(doc['last_page']), '-enc', 'UTF-8', str(pdf), str(text_path)], check=True)
        text = text_path.read_text(encoding='utf-8')
        if len(re.findall(r'[А-Яа-яЁё]', text)) < 100:
            raise ValueError(f'Insufficient Cyrillic text in {pdf}; manual extraction required')
        provisions, warnings = parse(text)
        date_file = pdf.with_suffix('.retrieved-on')
        retrieved_on = date_file.read_text().strip() if date_file.exists() else None
        mentions = collect_references(doc['number'], provisions)
        out['documents'].append({**doc, 'source_sha256': digest(pdf.read_bytes()), 'retrieved_on': retrieved_on, 'provisions': provisions, 'reference_candidates': mentions, 'warnings': warnings})
        print(f'{doc["number"]}: {len(provisions)} provision candidates; {len(mentions)} reference candidates; {len(warnings)} warnings')
    DRAFT.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Review the source PDFs and candidate text in {DRAFT}; do not import until corrected.')


def http(url, method='GET', obj=None, auth=None, raw=None, timeout=120):
    headers = {'Content-Type': 'application/x-ndjson' if raw is not None else 'application/json'}
    if auth:
        headers['Authorization'] = 'Basic ' + base64.b64encode(auth.encode()).decode()
    data = raw if raw is not None else (json.dumps(obj, ensure_ascii=False).encode() if obj is not None else None)
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'{method} {url}: HTTP {exc.code}: {exc.read(500).decode(errors="replace")}') from exc


def graph(statements, auth):
    response = http(GRAPH + '/db/neo4j/tx/commit', 'POST', {'statements': [{'statement': q, 'parameters': p} for q,p in statements]}, auth=auth)
    if response.get('errors'):
        raise RuntimeError('Neo4j: ' + json.dumps(response['errors'], ensure_ascii=False))
    return response['results']


def act_id(doc):
    return stable(doc['authority'], doc['type'], number(doc['number']), doc['adopted_on'])


def verify(data):
    if data.get('reviewed') is not True:
        raise ValueError('Set reviewed=true only after comparing provisions with the original PDFs')
    if not data.get('documents'):
        raise ValueError('No documents')
    ids, numbers = set(), set()
    for doc in data['documents']:
        if doc.get('warnings'):
            raise ValueError(f'{doc["number"]}: resolve all warnings before import')
        if digest(source_path(doc).read_bytes()) != doc['source_sha256']:
            raise ValueError(f'{doc["number"]}: source hash mismatch')
        for date_key in ('adopted_on','published_on','registered_on'):
            if doc.get(date_key):
                dt.date.fromisoformat(doc[date_key])
        a = act_id(doc)
        n = number(doc['number'])
        if a in ids or n in numbers:
            raise ValueError('Pilot expects one edition per act and distinct numbers')
        ids.add(a)
        numbers.add(n)
        paths = set()
        if not doc.get('provisions'):
            raise ValueError('No provisions')
        for item in doc['provisions']:
            p, t = item['path'].strip(), item['text'].strip()
            if not p or not t or p in paths:
                raise ValueError(f'Empty or duplicate provision path: {p!r}')
            first, last = item.get('first_page', doc['first_page']), item.get('last_page', doc['last_page'])
            if not (type(first) is int and type(last) is int and doc['first_page'] <= first <= last <= doc['last_page']):
                raise ValueError(f'Invalid source page range: {p!r}')
            paths.add(p)
    for doc in data['documents']:
        if doc.get('amends') and number(doc['amends']) not in numbers:
            raise ValueError('Unknown amendment target in this batch')


ACT = '''MERGE (a:Authority {id:$authority_id}) SET a.name=$authority
MERGE (d:Act {id:$act_id}) SET d.number_normalized=$number, d.title=$title, d.type=$type,
 d.adoption_date=$adopted_on, d.registration_date=$registered_on, d.registration_number=$registration_number,
 d.publication_date=$published_on, d.topic=$topic
MERGE (d)-[:ISSUED_BY]->(a)
MERGE (e:Edition {id:$edition_id}) SET e.act_id=$act_id, e.label=$edition_label, e.source_url=$source_url,
 e.source_sha256=$source_sha256, e.publication_date=$published_on, e.retrieved_on=$retrieved_on, e.coverage=$coverage,
 e.footnotes_json=$footnotes_json, e.signature=$signature, e.reference_candidates_json=$reference_candidates_json
MERGE (d)-[:HAS_EDITION]->(e)'''
PROVISION = '''MATCH (d:Act {id:$act_id}), (e:Edition {id:$edition_id})
MERGE (p:Provision {id:$provision_id}) SET p.path=$path, p.act_id=$act_id
MERGE (d)-[:HAS_PROVISION]->(p)
MERGE (v:ProvisionVersion {id:$provision_version_id}) SET v.text=$text, v.provision_id=$provision_id,
 v.edition_id=$edition_id, v.source_url=$source_url, v.source_sha256=$source_sha256, v.validity_verified=false,
 v.source_first_page=$source_first_page, v.source_last_page=$source_last_page
MERGE (p)-[:HAS_VERSION]->(v) MERGE (e)-[:INCLUDES]->(v)'''
CONTAINS = '''MATCH (p:Provision {id:$parent}), (c:Provision {id:$child}) MERGE (p)-[:CONTAINS]->(c)'''
AMENDS = '''MATCH (s:Act {id:$source}), (t:Act {id:$target})
MERGE (s)-[r:AMENDS {source_sha256:$hash}]->(t) SET r.source_url=$url, r.evidence='document_title', r.verified=true'''


def plan(data):
    statements, passages = [], []
    by_number = {number(doc['number']): act_id(doc) for doc in data['documents']}
    for doc in data['documents']:
        a = act_id(doc)
        e = stable(a, doc['edition_label'], doc['source_sha256'])
        source = doc['url'] + '#page=' + str(doc['first_page'])
        meta = {'authority_id': stable(doc['authority']), 'authority': doc['authority'], 'act_id': a,
                'edition_id': e, 'number': number(doc['number']), 'title': doc['title'], 'type': doc['type'],
                'adopted_on': doc['adopted_on'], 'registered_on': doc.get('registered_on'), 'registration_number': doc.get('registration_number'),
                'published_on': doc.get('published_on'), 'topic': doc['topic'], 'edition_label': doc['edition_label'],
                'source_url': source, 'source_sha256': doc['source_sha256'], 'retrieved_on': doc['retrieved_on'], 'coverage': data['scope'],
                'footnotes_json': json.dumps(doc.get('footnotes', []), ensure_ascii=False),
                'signature': doc.get('signature'),
                'reference_candidates_json': json.dumps({'body': doc.get('reference_candidates', []), 'footnotes': doc.get('footnote_reference_candidates', [])}, ensure_ascii=False)}
        statements.append((ACT, meta))
        paths = {item['path'].strip() for item in doc['provisions']}
        for item in doc['provisions']:
            path, text = item['path'].strip(), item['text'].strip()
            p = stable(a, path)
            v = stable(p, e, digest(text.encode()))
            first = item.get('first_page', doc['first_page'])
            last = item.get('last_page', doc['last_page'])
            common = {'act_id': a, 'edition_id': e, 'provision_id': p, 'provision_version_id': v,
                      'path': path, 'source_url': doc['url'] + '#page=' + str(first), 'source_sha256': doc['source_sha256']}
            statements.append((PROVISION, {**common, 'text': text, 'source_first_page': first, 'source_last_page': last}))
            for i, part in enumerate(chunks(text)):
                passages.append({**common, 'id': stable(v, i), 'number_normalized': number(doc['number']),
                                 'act_type': doc['type'], 'topic': doc['topic'], 'title': doc['title'], 'text': part,
                                 'validity_verified': False})
        for path in sorted(paths):
            parent = None
            if ' / п. ' in path:
                article_path, local = path.rsplit(' / п. ', 1)
                candidate = article_path + ' / п. ' + local.rsplit('.', 1)[0] if '.' in local else article_path
                parent = candidate if candidate in paths else article_path
            elif path.startswith('п. '):
                local = path[3:]
                if '.' in local:
                    candidate = 'п. ' + local.rsplit('.', 1)[0]
                    parent = candidate if candidate in paths else 'Глава ' + local.split('.')[0]
            if parent in paths and parent != path:
                statements.append((CONTAINS, {'parent': stable(a, parent), 'child': stable(a, path)}))
    for doc in data['documents']:
        if doc.get('amends'):
            statements.append((AMENDS, {'source': act_id(doc), 'target': by_number[number(doc['amends'])],
                                       'hash': doc['source_sha256'], 'url': doc['url'] + '#page=' + str(doc['first_page'])}))
    return statements, passages


def embedding_batch(batch):
    # Small batches for the existing CPU-only WSL deployment.
    inputs = [p['title'][:100] + ' | ' + p['path'] + ' | ' + p['text'] for p in batch]
    result = http(ML + '/embed', 'POST', {'kind': 'passage', 'texts': inputs}, timeout=900)
    vectors = result['vectors']
    if result['model'] != 'intfloat/multilingual-e5-small' or result['dimension'] != 384 or len(vectors) != len(batch):
        raise ValueError('Unexpected embedding response')
    for row, vector in zip(batch, vectors):
        if len(vector) != 384 or not all(math.isfinite(x) for x in vector):
            raise ValueError('Invalid embedding vector')
        row['embedding'] = vector


def apply():
    data = json.loads(DRAFT.read_text(encoding='utf-8'))
    verify(data)
    statements, passages = plan(data)
    auth = subprocess.check_output(['docker','compose','exec','-T','neo4j','printenv','NEO4J_AUTH'], cwd=ROOT, text=True).strip().replace('/', ':', 1)
    # Refuse changes to an already imported edition in this pilot. Same-input retries are safe.
    fingerprints = []
    for doc in data['documents']:
        edition_id = stable(act_id(doc), doc['edition_label'], doc['source_sha256'])
        fingerprint = stable(doc['provisions'], doc.get('amends'), doc.get('footnotes', []), doc.get('signature'), doc.get('reference_candidates', []), doc.get('footnote_reference_candidates', []))
        check = graph([('MATCH (e:Edition {id:$id}) RETURN e.import_fingerprint', {'id': edition_id})], auth)
        rows = check[0]['data']
        if rows and rows[0]['row'][0] != fingerprint:
            raise ValueError(f'{doc["number"]}: edition already exists with different input; explicit reindex/migration required')
        fingerprints.append(('MATCH (e:Edition {id:$id}) SET e.import_fingerprint=$fingerprint', {'id': edition_id, 'fingerprint': fingerprint}))
    statements.extend(fingerprints)
    # First compute all embeddings. A failed model request must not publish incomplete data.
    for i in range(0, len(passages), 8):
        embedding_batch(passages[i:i+8])
        print(f'Embeddings: {min(i+8,len(passages))}/{len(passages)}', flush=True)
    # One graph transaction. Re-running the identical reviewed input uses stable IDs.
    graph(statements, auth)
    for i in range(0, len(passages), 32):
        lines = []
        for row in passages[i:i+32]:
            lines += [json.dumps({'index': {'_index': INDEX, '_id': row['id']}}), json.dumps(row, ensure_ascii=False, allow_nan=False)]
        result = http(SEARCH + '/_bulk', 'POST', raw=('\n'.join(lines)+'\n').encode())
        if result.get('errors'):
            errors = [x for x in result['items'] if x.get('index',{}).get('error')]
            raise RuntimeError('Bulk indexing failed; graph committed and index may be partial. Retry unchanged input. ' + str(errors[:2]))
    http(SEARCH + '/' + INDEX + '/_refresh', 'POST')
    print(f'Imported: {len(data["documents"])} acts, {sum(len(x["provisions"]) for x in data["documents"])} provisions, {len(passages)} passages; date validity unverified.')
    print('Index count (all batches):', http(SEARCH + '/' + INDEX + '/_count')['count'])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['prepare', 'refresh-references', 'validate', 'apply'])
    args = p.parse_args()
    try:
        if args.command == 'prepare':
            prepare()
        elif args.command == 'refresh-references':
            refresh_references()
        elif args.command == 'validate':
            data = json.loads(DRAFT.read_text(encoding='utf-8'))
            verify(data)
            statements, passages = plan(data)
            print(f'Validation passed: {len(statements)} graph statements, {len(passages)} passages. No database changes.')
        else:
            apply()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
