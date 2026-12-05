"""Persistent, progressively searchable evidence; one bounded SQLite writer."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time

from app.document_pipeline import Documents
from app.import_pipeline import ROOT

INDEX_VERSION = 2
STOP = set('a an the what which who where when why how is are was were do does did of in on to for and or me tell explain please book document this that it'.split())


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def prepare_unit(item):
    """Pure preparation, suitable for a bounded process pool; never execute content."""
    file_id, number, raw = item
    unit=json.loads(raw); segments=[]; pending=[]; length=0
    def flush():
        nonlocal pending,length
        if pending:
            segment={**pending[0], 'text': ''.join(p['text'] for p in pending)}
            if 'line_end' in pending[-1]: segment['line_end']=pending[-1]['line_end']
            segments.append(segment);pending=[];length=0
    for segment in unit.get('segments',[]):
        # Group short physical text lines, but retain PDF blocks and their geometry.
        if segment.get('kind')=='text' and 'bbox' not in segment and 'paragraph' not in segment:
            if length+len(segment.get('text',''))>1800:flush()
            pending.append(segment);length+=len(segment.get('text',''))
        else:
            flush();segments.append(segment)
    flush()
    for asset in unit.get('assets',[]):
        ocr=asset.get('ocr')
        if ocr and ocr.get('text'):
            segments.append({'kind':'ocr_text',**ocr,'asset':asset['path'],
                             'bbox':asset.get('bbox'),'coordinate_space':'image_pixels'})
    prepared=[]
    for index,segment in enumerate(segments):
        kind=segment.get('kind','text');text=segment.get('text','')
        if kind=='table_row':text=' | '.join(str(v) for v in segment['cells'])
        elif kind=='table':text='\n'.join(' | '.join('' if v is None else str(v) for v in row) for row in segment['rows'])
        elif kind=='chart_data':text=json.dumps(segment.get('series',[]),ensure_ascii=False)
        if not text.strip() and kind not in ('table_row','table'):continue
        locator={**unit.get('locator',{})}
        for key in ('line_start','line_end','bbox','paragraph','row','table','coordinate_space','dpi','asset'):
            if key in segment:locator[key]=segment[key]
        locator['coverage_gaps']=unit.get('gaps',[])
        prepared.append((index,kind,text,locator,segment))
    return file_id,number,fingerprint(unit),prepared


class Collections:
    def __init__(self,root=None,documents=None):
        self.root=Path(root or ROOT/'data/collections');self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.documents=documents or Documents()
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS collections(id TEXT PRIMARY KEY,generation TEXT,name TEXT,source_token TEXT,updated REAL);
            CREATE TABLE IF NOT EXISTS indexed_units(collection_id TEXT,generation TEXT,file_id TEXT,unit INTEGER,digest TEXT,
                PRIMARY KEY(collection_id,generation,file_id,unit));
            CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY,collection_id TEXT,generation TEXT,file_id TEXT,
                unit INTEGER,segment INTEGER,kind TEXT,text TEXT,locator TEXT,data TEXT);
            CREATE INDEX IF NOT EXISTS evidence_scope ON evidence(collection_id,generation,file_id,unit,segment);
            CREATE VIRTUAL TABLE IF NOT EXISTS evidence_fts USING fts5(text,content='evidence',content_rowid='rowid',tokenize='unicode61');
            CREATE TRIGGER IF NOT EXISTS evidence_ai AFTER INSERT ON evidence BEGIN
                INSERT INTO evidence_fts(rowid,text) VALUES(new.rowid,new.text); END;
            CREATE TRIGGER IF NOT EXISTS evidence_ad AFTER DELETE ON evidence BEGIN
                INSERT INTO evidence_fts(evidence_fts,rowid,text) VALUES('delete',old.rowid,old.text); END;
            CREATE TABLE IF NOT EXISTS collection_sessions(session_id TEXT PRIMARY KEY,collection_id TEXT);
            CREATE TABLE IF NOT EXISTS index_errors(collection_id TEXT PRIMARY KEY,error TEXT,updated REAL);
            CREATE TABLE IF NOT EXISTS indexed_sources(collection_id TEXT,file_id TEXT,sha256 TEXT,index_version INTEGER,
                PRIMARY KEY(collection_id,file_id));
            ''')

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.root/'collections.sqlite3',timeout=15);db.row_factory=sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL')
        try:
            with db:yield db
        finally:db.close()

    def source_token(self,collection_id):
        with self.documents.db() as db:
            files=[tuple(r) for r in db.execute('SELECT file_id,sha256,state,total_units,error FROM files WHERE import_id=? ORDER BY file_id',(collection_id,))]
            units=tuple(db.execute('SELECT COUNT(*),MAX(rowid) FROM units WHERE import_id=?',(collection_id,)).fetchone())
        return fingerprint([INDEX_VERSION,files,units,self.manifest(collection_id)])

    def manifest(self,collection_id):
        path=self.documents.root.parent/'imports'/collection_id/'manifest.json'
        return json.loads(path.read_text()) if path.is_file() else {}

    def sync(self,collection_id,context=None,executor=None):
        import fcntl
        with (self.root/(fingerprint(collection_id)+'.sync.lock')).open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            return self._sync(collection_id,context,executor)

    def _sync(self,collection_id,context=None,executor=None):
        source=self.documents.summary(collection_id)
        if not source['files']:raise ValueError('No extracted files for that collection')
        token=self.source_token(collection_id)
        # Import IDs already pin the uploaded hash or remote revision. Registration
        # of later members must not create a new generation and reindex earlier files.
        generation=fingerprint([INDEX_VERSION,collection_id])[:24]
        name=source['files'][0]['path'] if len(source['files'])==1 else 'Import '+collection_id[:8]
        with self.db() as db:
            previous=db.execute('SELECT generation FROM collections WHERE id=?',(collection_id,)).fetchone()
            known={r[0]:(r[1],r[2]) for r in db.execute('SELECT file_id,sha256,index_version FROM indexed_sources WHERE collection_id=?',(collection_id,))}
            changed=[(f['file_id'],f['sha256']) for f in source['files'] if f['file_id'] in known and known[f['file_id']][0]!=f['sha256']]
            if previous and known and all(v[1]==INDEX_VERSION for v in known.values()):
                generation=fingerprint([previous[0],changed])[:24] if changed else previous[0]
            db.execute('INSERT INTO collections VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET generation=excluded.generation,name=excluded.name,updated=excluded.updated',
                       (collection_id,generation,name,'',time.time()))
            for f in source['files']:
                db.execute('INSERT OR REPLACE INTO indexed_sources VALUES(?,?,?,?)',(collection_id,f['file_id'],f['sha256'],INDEX_VERSION))
            db.execute('DELETE FROM evidence WHERE collection_id=? AND generation!=?',(collection_id,generation))
            db.execute('DELETE FROM indexed_units WHERE collection_id=? AND generation!=?',(collection_id,generation))
        # Fetch only a few units at once; preparation can use two processes, while
        # a single short transaction commits each unit and its FTS rows atomically.
        last=('',0)
        while True:
            if context:context.check()
            with self.documents.db() as db:
                batch=[tuple(r) for r in db.execute('SELECT file_id,unit,data FROM units WHERE import_id=? AND (file_id,unit)>(?,?) ORDER BY file_id,unit LIMIT 8',(collection_id,*last))]
            if not batch:break
            results=executor.map(prepare_unit,batch) if executor and len(batch)>1 else map(prepare_unit,batch)
            for file_id,number,digest,segments in results:
                if context:context.check()
                with self.db() as db:
                    saved=db.execute('SELECT digest FROM indexed_units WHERE collection_id=? AND generation=? AND file_id=? AND unit=?',(collection_id,generation,file_id,number)).fetchone()
                    if saved and saved[0]==digest:continue
                    if shutil.disk_usage(self.root).free < 256*1024**2:
                        raise OSError('Index storage reserve reached')
                    db.execute('DELETE FROM evidence WHERE collection_id=? AND generation=? AND file_id=? AND unit=?',(collection_id,generation,file_id,number))
                    for index,kind,text,locator,data in segments:
                        evidence_id=fingerprint([collection_id,generation,file_id,number,index,text,locator,data])[:40]
                        db.execute('INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?)',(evidence_id,collection_id,generation,file_id,number,index,kind,text,json.dumps(locator),json.dumps(data)))
                    db.execute('INSERT OR REPLACE INTO indexed_units VALUES(?,?,?,?,?)',(collection_id,generation,file_id,number,digest))
            last=(batch[-1][0],batch[-1][1])
        # A concurrently arriving page changes the token and triggers another pass.
        with self.db() as db:
            db.execute('UPDATE collections SET source_token=?,updated=? WHERE id=?',(token,time.time(),collection_id))
            db.execute('DELETE FROM index_errors WHERE collection_id=?',(collection_id,))
        return self.status(collection_id)

    def status(self,collection_id):
        with self.db() as db:
            collection=db.execute('SELECT * FROM collections WHERE id=?',(collection_id,)).fetchone()
            if not collection:raise ValueError('Unknown collection')
            generation=collection['generation']
            counts={r[0]:r[1] for r in db.execute('SELECT file_id,COUNT(*) FROM indexed_units WHERE collection_id=? AND generation=? GROUP BY file_id',(collection_id,generation))}
            revision=fingerprint([tuple(r) for r in db.execute('SELECT file_id,unit,digest FROM indexed_units WHERE collection_id=? AND generation=? ORDER BY file_id,unit',(collection_id,generation))])
            saved={(r[0],r[1]):r[2] for r in db.execute('SELECT file_id,unit,digest FROM indexed_units WHERE collection_id=? AND generation=?',(collection_id,generation))}
            error=db.execute('SELECT error FROM index_errors WHERE collection_id=?',(collection_id,)).fetchone()
        source=self.documents.summary(collection_id);files=[]
        by_file={}
        for (file_id,unit),digest in saved.items():by_file.setdefault(file_id,{})[unit]=digest
        with self.documents.db() as db:
            for f in source['files']:
                gaps=set();unit_digests={};hash_consistent=True
                for r in db.execute('SELECT unit,data FROM units WHERE import_id=? AND file_id=?',(collection_id,f['file_id'])):
                    data=json.loads(r[1]);gaps.update(data.get('gaps',[]));unit_digests[r[0]]=fingerprint(data)
                    unit_hash=data.get('locator',{}).get('source_sha256')
                    if unit_hash and unit_hash!=f['sha256']:
                        hash_consistent=False;gaps.add('source_hash_mismatch')
                indexed_digests=by_file.get(f['file_id'],{})
                source_revision=fingerprint([f['sha256'],f['state'],f['total_units'],f['error'],unit_digests])
                files.append({**f,'indexed_units':counts.get(f['file_id'],0),'coverage_gaps':sorted(gaps),
                              'index_caught_up':hash_consistent and unit_digests==indexed_digests,'source_revision':source_revision})
        indexed=sum(counts.values());total=source['total_units']
        manifest=self.manifest(collection_id);notes=manifest.get('coverage_notes',[])
        expected={(m['path'],m.get('sha256')) for m in manifest.get('members',[]) if not m['path'].lower().endswith('.zip')}
        accounted={(f['path'],f['sha256']) for f in files}
        missing=expected-accounted
        extraction_complete=not missing and all(f['state'] in ('extracted','partial','unsupported') for f in files)
        caught_up=indexed==source['completed_units'] and all(f['index_caught_up'] for f in files) and collection['source_token']==self.source_token(collection_id)
        complete=source['coverage_complete'] and extraction_complete and caught_up and not notes
        return {'collection_id':collection_id,'generation':generation,'name':collection['name'],'files':files,
                'indexed_units':indexed,'total_units':total,'gap_count':source['gap_count'],
                'extraction_complete':extraction_complete,'coverage_complete':complete,'index_caught_up':caught_up,
                'status':'ready' if complete else ('partial' if extraction_complete and caught_up else 'building'),
                'indexed':indexed>0,'class_ready':False,'index_version':INDEX_VERSION,
                'error':error[0] if error else None,'source_coverage_notes':notes,
                'index_revision':revision,'source_revision':fingerprint([f['source_revision'] for f in files]),
                'expected_files':len(expected) if manifest else len(files),
                'accounted_files':len(files),'missing_files':sorted(path for path,sha in missing)}

    def list(self):
        with self.db() as db:ids=[r[0] for r in db.execute('SELECT id FROM collections ORDER BY updated DESC')]
        return [self.status(i) for i in ids]

    def resolve(self,collection_id='',session_id='voice'):
        if collection_id:
            with self.db() as db:
                found=db.execute('SELECT id FROM collections WHERE id=? OR name=?',(collection_id,collection_id)).fetchall()
            if len(found)!=1:raise ValueError('Specify an exact collection ID or unique collection name')
            return found[0][0]
        with self.db() as db:
            selected=db.execute('SELECT collection_id FROM collection_sessions WHERE session_id=?',(session_id,)).fetchone()
            if selected:return selected[0]
            ids=[r[0] for r in db.execute('SELECT id FROM collections')]
        if len(ids)!=1:raise ValueError('Choose which collection to use')
        return ids[0]

    def select(self,session_id,collection_id):
        chosen=self.resolve(collection_id,session_id)
        with self.db() as db:db.execute('INSERT OR REPLACE INTO collection_sessions VALUES(?,?)',(session_id,chosen))
        return self.status(chosen)

    @staticmethod
    def unpack(row):
        value=dict(row)
        for key in ('locator','data'):value[key]=json.loads(value[key])
        return value

    def read(self,evidence_id):
        with self.db() as db:
            row=db.execute('SELECT e.* FROM evidence e JOIN collections c ON c.id=e.collection_id AND c.generation=e.generation WHERE e.id=?',(evidence_id,)).fetchone()
            checkpoint=db.execute('SELECT digest FROM indexed_units WHERE collection_id=? AND generation=? AND file_id=? AND unit=?',
                                  (row['collection_id'],row['generation'],row['file_id'],row['unit'])).fetchone() if row else None
        if not row:raise ValueError('Evidence is missing or belongs to a stale generation')
        with self.documents.db() as db:
            source=db.execute('SELECT u.data,f.sha256 FROM units u JOIN files f ON f.import_id=u.import_id AND f.file_id=u.file_id WHERE u.import_id=? AND u.file_id=? AND u.unit=?',(row['collection_id'],row['file_id'],row['unit'])).fetchone()
        if not source or not checkpoint or fingerprint(json.loads(source[0]))!=checkpoint[0]:
            raise ValueError('Evidence extraction changed; wait for indexing to catch up')
        unit_hash=json.loads(source[0]).get('locator',{}).get('source_sha256')
        if unit_hash and unit_hash!=source[1]:raise ValueError('Evidence source hash changed; extraction must be refreshed')
        return self.unpack(row)

    def records(self,collection_id,kinds=None):
        with self.db() as db:
            query='SELECT e.* FROM evidence e JOIN collections c ON e.collection_id=c.id AND e.generation=c.generation WHERE e.collection_id=?'
            args=[collection_id]
            if kinds:
                query+=' AND e.kind IN ('+','.join('?' for _ in kinds)+')';args+=list(kinds)
            query+=' ORDER BY e.file_id,e.unit,e.segment'
            for row in db.execute(query,args):yield self.unpack(row)

    def search(self,collection_id,query,limit=8):
        words=list(dict.fromkeys(w.lower() for w in re.findall(r'[^\W_]+',query[:2000],re.UNICODE) if w.lower() not in STOP))[:24]
        if not words:return []
        expression=' OR '.join('"'+w+'"' for w in words)
        with self.db() as db:
            rows=db.execute('SELECT e.*,bm25(evidence_fts) score FROM evidence_fts JOIN evidence e ON e.rowid=evidence_fts.rowid JOIN collections c ON c.id=e.collection_id AND c.generation=e.generation WHERE evidence_fts MATCH ? AND e.collection_id=? ORDER BY score LIMIT ?',
                            (expression,collection_id,max(1,min(int(limit),20)))).fetchall()
        return [self.unpack(r) for r in rows]

    def neighbors(self,evidence_id,radius=1,limit=8):
        source=self.read(evidence_id)
        with self.db() as db:
            rows=db.execute('WITH nearby AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY unit ORDER BY segment) position FROM evidence WHERE collection_id=? AND generation=? AND file_id=? AND unit BETWEEN ? AND ? AND kind=? AND LENGTH(text)>50) SELECT id,collection_id,generation,file_id,unit,segment,kind,text,locator,data FROM nearby WHERE position<=3 ORDER BY CASE WHEN unit>=? THEN unit-? ELSE ?-unit+3 END,segment LIMIT ?',
                (source['collection_id'],source['generation'],source['file_id'],source['unit']-min(radius,2),source['unit']+min(radius,2),'text',source['unit'],source['unit'],source['unit'],min(limit,12))).fetchall()
        return [self.unpack(r) for r in rows]

    def context(self,evidence_id,before=1,after=3):
        """Preserve adjacent PDF blocks, including short roles and names."""
        source=self.read(evidence_id)
        with self.db() as db:
            rows=db.execute('SELECT * FROM evidence WHERE collection_id=? AND generation=? AND file_id=? AND unit=? AND segment BETWEEN ? AND ? AND kind=? ORDER BY segment',
                (source['collection_id'],source['generation'],source['file_id'],source['unit'],
                 source['segment']-min(before,3),source['segment']+min(after,4),'text')).fetchall()
        return [self.unpack(row) for row in rows]

    def record_context(self,evidence_id,limit=16):
        """Read a bounded directory record, stopping at the next record header.

        Numbered titles with bracketed identifiers identify record boundaries;
        ordinary prose/PDF blocks retain the existing neighboring-block path.
        """
        source=self.read(evidence_id);limit=max(1,min(int(limit),16))
        heading=re.compile(r'^\s*(?:\d{1,4}\s*[·•.)-]\s+|#{1,6}\s+).+\[[\w-]{2,40}\]\s*$')
        with self.db() as db:
            rows=db.execute('SELECT * FROM evidence WHERE collection_id=? AND generation=? AND file_id=? AND unit=? AND kind=? AND segment BETWEEN ? AND ? ORDER BY segment',
                (source['collection_id'],source['generation'],source['file_id'],source['unit'],'text',
                 source['segment']-limit,source['segment']+limit)).fetchall()
        records=[self.unpack(row) for row in rows]
        starts=[i for i,e in enumerate(records) if e['segment']<=source['segment'] and heading.fullmatch(e['text'])]
        if not starts:return []
        start=starts[-1]
        end=next((i for i in range(start+1,len(records)) if heading.fullmatch(records[i]['text'])),len(records))
        return records[start:min(end,start+limit)]

    def page_context(self,evidence_id,limit=128):
        """Current text blocks from the same source page/unit, with a hard bound."""
        source=self.read(evidence_id);limit=max(1,min(int(limit),128))
        with self.db() as db:
            rows=db.execute('SELECT * FROM evidence WHERE collection_id=? AND generation=? AND file_id=? AND unit=? AND kind=? ORDER BY segment LIMIT ?',
                (source['collection_id'],source['generation'],source['file_id'],source['unit'],'text',limit+1)).fetchall()
        if len(rows)>limit or sum(len(row['text']) for row in rows)>40000:
            raise ValueError('Relationship page exceeds bounded context')
        return [self.read(row['id']) for row in rows]

    def graph_context(self,evidence_id):
        source=self.read(evidence_id)
        with self.db() as db:
            rows=db.execute('SELECT id FROM evidence WHERE collection_id=? AND generation=? AND file_id=? AND unit=? AND kind=? LIMIT 4',
                (source['collection_id'],source['generation'],source['file_id'],source['unit'],'org_chart')).fetchall()
        return [self.read(row['id']) for row in rows]

    def route(self,query,preferred='',limit=3):
        terms=[w.lower() for w in re.findall(r'[^\W_]+',query[:2000],re.UNICODE) if w.lower() not in STOP][:20]
        result=[preferred] if preferred else []
        if not terms:return result
        expression=' OR '.join('"'+w+'"' for w in terms)
        with self.db() as db:
            rows=db.execute('SELECT DISTINCT e.collection_id FROM evidence_fts JOIN evidence e ON e.rowid=evidence_fts.rowid JOIN collections c ON c.id=e.collection_id AND c.generation=e.generation WHERE evidence_fts MATCH ? ORDER BY bm25(evidence_fts) LIMIT ?',
                            (expression,max(1,min(int(limit),3)))).fetchall()
        for row in rows:
            if row[0] not in result:result.append(row[0])
            if len(result)>=limit:break
        return result[:limit]


def index_child(parent_pid):
    from app.document_pipeline import parent_death
    import resource
    parent_death(parent_pid)()
    resource.setrlimit(resource.RLIMIT_AS,(512*1024**2,512*1024**2))


def serve():
    """Independent indexer overlaps extraction; at most two preparation children."""
    import fcntl
    from concurrent.futures import ProcessPoolExecutor
    store=Collections()
    if hasattr(os,'setpriority'):os.setpriority(os.PRIO_PROCESS,0,10)
    if hasattr(os,'sched_setaffinity'):
        cpus=sorted(os.sched_getaffinity(0));os.sched_setaffinity(0,set(cpus[-3:-1] or cpus[:1]))
    with (store.root/'indexer.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with index_pool() as executor:
            while True:
                with store.documents.db() as db:ids=[r[0] for r in db.execute('SELECT DISTINCT import_id FROM files')]
                for collection_id in ids:
                    token=store.source_token(collection_id)
                    with store.db() as db:previous=db.execute('SELECT source_token FROM collections WHERE id=?',(collection_id,)).fetchone()
                    if previous and previous[0]==token:continue
                    try:store.sync(collection_id,executor=executor)
                    except (sqlite3.Error,OSError,ValueError) as exc:
                        with store.db() as db:db.execute('INSERT OR REPLACE INTO index_errors VALUES(?,?,?)',(collection_id,type(exc).__name__,time.time()))
                        print(json.dumps({'collection_id':collection_id,'stage':'index','error':type(exc).__name__}),flush=True)
                time.sleep(2)


def index_pool():
    # Forked children retain the collection flock held during their creation,
    # which deadlocks the next sync. Spawn starts with fresh file descriptors.
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    return ProcessPoolExecutor(max_workers=2,mp_context=get_context('spawn'),
                               initializer=index_child,initargs=(os.getpid(),))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=('worker','sync','list','status','search'))
    parser.add_argument('collection_id',nargs='?');parser.add_argument('--query',default='');args=parser.parse_args()
    if args.action=='worker':serve();return
    store=Collections()
    if args.action=='list':result=store.list()
    elif args.action=='sync':result=store.sync(args.collection_id)
    elif args.action=='status':result=store.status(args.collection_id)
    else:result=store.search(args.collection_id,args.query)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
