"""Deterministic document mode: validated excerpts reach speech without rewriting."""
import re
from app.collections import Collections
from app.grounded_qa import GroundedQA
from app.table_calculations import TableCalculations
from app.answer_service import AnswerService


_REPEAT_REQUESTS = {'say that again', 'repeat that', 'repeat your last answer',
                    'what did you just say'}
_REFERENCE_REQUESTS = _REPEAT_REQUESTS | {
    'what page was that', 'what line was that', 'where was that',
    'explain that', 'explain it', 'tell me more', 'what about it'}


def _reference_collections(store, session_id):
    with store.db() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='qa_sessions'").fetchone()
        if not exists:
            return []
        return [row['collection_id'] for row in db.execute(
            'SELECT collection_id FROM qa_sessions WHERE session_id=?', (session_id,))]


def _clear_references(store, session_id, collection_id=None):
    AnswerService(store,web_search=False).forget(session_id)
    with store.db() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='qa_sessions'").fetchone()
        if exists:
            if collection_id is None:
                db.execute('DELETE FROM qa_sessions WHERE session_id=?', (session_id,))
            else:
                db.execute('DELETE FROM qa_sessions WHERE session_id=? AND collection_id=?',
                           (session_id, collection_id))


def table_turn(question,store,cid):
    normal=question.lower().strip(' .!?')
    aggregate=re.match(r'^(?:what is |calculate |give me )?(?:the )?(sum|total|average|mean|minimum|maximum|count|number of rows)\b(.*)',question.strip().rstrip('?!').removesuffix('.'),re.I)
    if aggregate and re.match(r'^what is\b',normal) and not re.match(r'^\s+(?:of|for|in|column|rows?)\b',aggregate[2],re.I):
        # "What is mean pooling?" asks for a concept, not a table mean.
        return None
    if normal not in ('list tables','show tables') and not aggregate:return None
    calculator=TableCalculations(store)
    tables=calculator.list_tables(cid)
    if not tables:return 'No native tables are indexed in this collection.'
    if not aggregate:
        return 'Tables: '+ '; '.join(f"{i}: {', '.join(map(str,t['columns']))}" for i,t in enumerate(tables,1))[:850]
    tail=aggregate[2];table_number=re.search(r'\b(?:in |from )?table (\d+)\b',tail,re.I)
    if table_number:
        number=int(table_number[1]);tail=tail[:table_number.start()]+tail[table_number.end():]
        if not 1<=number<=len(tables):return 'Choose a table number from the table list.'
        table=tables[number-1]
    elif len(tables)==1:table=tables[0]
    else:return 'Which table? Say list tables, then include its table number in the calculation.'
    requested=aggregate[1].lower()
    operation={'total':'sum','average':'mean','minimum':'min','maximum':'max','number of rows':'count'}.get(requested,requested)
    pieces=re.split(r'\s+where\s+',tail,maxsplit=1,flags=re.I)
    column_name=re.sub(r'^\s*(?:of |for |in )?(?:column )?','',pieces[0],flags=re.I).strip(' .!?')
    def column(name):
        matches=[value for value in table['columns'] if str(value).lower()==name.lower()]
        if not matches:
            aliases={'quantity':'qty','quantities':'qty','average':'avg','number':'no'}
            def canonical(value):
                return tuple(aliases.get(w,w) for w in re.findall(r'\w+',str(value).lower()))
            matches=[value for value in table['columns'] if canonical(value)==canonical(name)]
        if len(matches)!=1:raise ValueError('Specify an exact, unique column name.')
        return matches[0]
    try:
        chosen=column(column_name) if column_name else None
        filters=[]
        if len(pieces)==2:
            condition=re.fullmatch(r'(.+?)\s+(equals|is|greater than|less than)\s+(.+)',pieces[1],re.I)
            if not condition:raise ValueError('Use a single filter such as where Team equals a, or the structured calculation tool for multiple filters.')
            filters=[{'column':column(condition[1].strip()),'op':{'equals':'eq','is':'eq','greater than':'gt','less than':'lt'}[condition[2].lower()],'value':condition[3].strip()}]
        result=calculator.calculate(cid,table['table_id'],operation,chosen,filters)
    except ValueError as exc:return 'I could not calculate that: '+str(exc)
    source=result['citations'][0]['locator'].get('source_path','source table')
    return f"{operation}: {result['result']}, using {result['rows_used']} rows out of {result['total_data_rows']}. Source: {source}. The first row is assumed to be the header."


def handle_collection_turn(transcript,session_id='voice',store=None):
    text=transcript.strip();normal=text.lower().strip(' .!?')
    strict_request=bool(re.match(r'^(?:only use|use only|answer only from)\s+',text,re.I))
    selection=re.match(r'^(?:only use|use only|answer only from|use|select|switch to|read from)\s+(.+)',text,re.I)
    explicit=bool(re.search(r'\b(?:according to|from|in) (?:the |my |uploaded |imported )?(?:book|pdf|documents?|collection|csv)\b',normal))
    control=normal in ('list collections','list my collections','list imported documents','exit document mode','leave document mode')
    if store is None:
        # Ordinary voice turns must not initialize or scan a document database.
        from app.import_pipeline import ROOT
        if not (ROOT/'data/collections/collections.sqlite3').exists() and not(selection or explicit or control):return None
        store=Collections()
    with store.db() as db:
        selected=db.execute('SELECT collection_id FROM collection_sessions WHERE session_id=?',(session_id,)).fetchone()
    service=AnswerService(store)
    if normal in ('use all sources','search all sources','use all collections'):
        with store.db() as db:db.execute('INSERT OR REPLACE INTO answer_scope VALUES(?,?)',(session_id,'auto'))
        return 'Using relevant imported collections and available web sources. I will cite the sources for each answer.'
    if normal in ('exit document mode','leave document mode'):
        with store.db() as db:
            db.execute('DELETE FROM collection_sessions WHERE session_id=?',(session_id,))
            db.execute('DELETE FROM answer_scope WHERE session_id=?',(session_id,))
        _clear_references(store, session_id)
        return 'Document mode is off.'
    if control:
        available=store.list()
        return ('Available collections: '+ '; '.join(c['name']+' ('+c['status']+')' for c in available)) if available else 'No searchable collections are available yet.'
    # Avoid capturing commands such as "use Spotify" as document selections.
    if selection:
        target=selection.group(1).strip(' .!?')
        available=store.list()
        generic=bool(re.fullmatch(r'(?:the |my )?(?:uploaded |imported )?(?:book|pdf|document|collection|csv)',target,re.I))
        candidates=[c for c in available if c['collection_id']==target or c['name'].lower()==target.lower()
                    or c['name'].lower().removesuffix('.pdf')==target.lower()]
        if generic:
            candidates=[c for c in available if c['indexed_units']>0 and
                        (not re.search(r'book|pdf',target,re.I) or any(f['kind']=='pdf' for f in c['files']))]
        if not generic and not candidates:return None
        if len(candidates)!=1:return 'Choose a collection by its exact name: '+ '; '.join(c['name'] for c in available)
        chosen=store.select(session_id,candidates[0]['collection_id'])
        with store.db() as db:db.execute('INSERT OR REPLACE INTO answer_scope VALUES(?,?)',(session_id,'collection' if strict_request else 'auto'))
        lead='Using only ' if strict_request else 'Preferring '
        available='' if strict_request else ' Other permitted sources remain available.'
        return lead+chosen['name']+'.'+available+(' Coverage has gaps.' if not chosen['coverage_complete'] else '')
    # Direct QA/API calls can leave references without selecting voice mode.
    # Never guess across multiple collections or borrow another session's state.
    if not selected and normal in _REFERENCE_REQUESTS:
        references = _reference_collections(store, session_id)
        if len(references) > 1:
            return 'Choose a collection before referring to a previous source.'
        if references:
            try:
                store.select(session_id, references[0])
            except ValueError:
                return 'Which source or topic do you mean?'
            selected = True
    with store.db() as db:mode=db.execute('SELECT mode FROM answer_scope WHERE session_id=?',(session_id,)).fetchone()
    if not explicit and not selected and not mode:return None
    question=re.sub(r'\b(?:according to|from|in) (?:the |my |uploaded |imported )?(?:book|pdf|documents?|collection|csv)\b[, :]*','',text,flags=re.I).strip()
    if normal in _REPEAT_REQUESTS:
        question = 'say that again'
    # Preserve unrelated accepted actions while in document mode.
    if re.match(r'^(?:create|publish|upload|import|pause|resume|cancel|play|stop|send|turn)\b',normal):return None
    if normal in ('index status','collection status','document status'):
        try:status=store.status(store.resolve(session_id=session_id))
        except ValueError as exc:return str(exc)
        return f"{status['indexed_units']} of {status['total_units']} units indexed. Status: {status['status']}."
    try:
        cid = store.resolve(session_id=session_id)
        # Persist unambiguous one-off source questions for the next voice turn.
        if explicit:
            store.select(session_id, cid)
        table_message=table_turn(question,store,cid)
    except ValueError as exc:
        if not (mode and mode[0]=='auto'):return str(exc)
        cid='';table_message=None
    from app.analysis_execution import candidate as analysis_candidate
    if table_message is not None and not (analysis_candidate(question) and not re.search(r'\btable\s+\d+\b',question,re.I)):
        _clear_references(store, session_id, cid)
        return table_message
    scope=mode[0] if mode else 'auto'
    if explicit and not re.search(r'\b(?:other sources|web|internet|all sources)\b',text,re.I):scope='collection'
    if re.search(r'\bonly (?:from|using|in) (?:this |the )?(?:book|document|collection)\b',question,re.I):scope='collection'
    from app.analysis_execution import answer_request
    result=answer_request(question,cid,session_id,scope,store)
    if result['status']!='supported':return result['answer']
    if result.get('answer_style')=='explanation':return result.get('speech') or result['answer'][:950]
    if result['method']=='prior_evidence' and re.search(r'page|line|where',normal):return result['answer'][:950]
    first=result['citations'][0]
    # Exact substring remains verbatim; the full response/citations stay in QA state.
    quote=first['quote'][:420]
    source=first['source_label'][:200]
    warning=' Collection coverage has gaps.' if result['warnings'] else ''
    return 'Source excerpt: “'+quote+'” From '+source+'.'+warning
