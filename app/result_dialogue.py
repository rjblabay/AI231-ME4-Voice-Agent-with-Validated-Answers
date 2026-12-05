"""Session-scoped saved-result reads. These paths never plan or search the web."""
from dataclasses import dataclass,asdict
import hashlib,json,re,uuid
from app.result_contract import result_view,page

NUMBERS={'one':1,'two':2,'three':3,'four':4,'five':5,'six':6,'seven':7,'eight':8,'nine':9,'ten':10}


@dataclass(frozen=True)
class ReadRequest:
    intent:str
    count:int=3
    label:str=''
    previous:bool=False


def read_request(text):
    text=' '.join(re.findall(r"[a-z0-9']+",text.casefold()))
    text=re.sub(r'^(?:can|could|would|will) you (?:please )?','',text)
    text=re.sub(r'\s+for me$','',text)
    if text in {'more','next','next page','continue reading','read the rest'}:return ReadRequest('next')
    if text in {'just tell me','read it','say it','what did you find'}:return ReadRequest('read')
    if re.fullmatch(r"(?:you|we) (?:didn't|did not|didnt) (?:tell me|give me|answer)(?: the)? (?:answer|question)(?: to (?:the|my) question)?",text):return ReadRequest('correction')
    rank=re.fullmatch(r'(?:(?:what (?:are|were)|(?:tell|show|give|read|say|list)(?: me)?) (?:the )?)?(?:the )?top (\d+|one|two|three|four|five|six|seven|eight|nine|ten)(?: (?:for|from|of) (?:the |my )?(?:last|previous) (?:question|task|answer)(?: that i (?:ask|asked))?)?',text)
    if rank:
        n=NUMBERS.get(rank[1],int(rank[1]) if rank[1].isdigit() else 3)
        return ReadRequest('rank',max(1,min(n,1000)))
    core=re.sub(r'^(?:please )?(?:tell|show|give|read|say|list|open)(?: me)?\s+','',text)
    if re.fullmatch(r'(?:(?:the|that|my|last|previous|completed|successful|saved|save|full|complete|detailed|calculation|task|analysis) )*(?:results?|breakdown|answer|details|output)',core):
        return ReadRequest('read',previous=bool(re.search(r'\b(?:previous|completed|successful)\b',core)))
    label=re.fullmatch(r'(?:the |that )?([a-z ]{1,80}) (?:ranking|results?|breakdown)',core)
    if label:return ReadRequest('read',label=label[1])
    return None


def _db(tasks):
    with tasks.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS result_dialogue(session_id TEXT PRIMARY KEY,task_id TEXT,digest TEXT,cursor INTEGER,pending TEXT,end_cursor INTEGER,rank_limit INTEGER DEFAULT 0)')
        if 'rank_limit' not in {r[1] for r in db.execute('PRAGMA table_info(result_dialogue)')}:
            db.execute('ALTER TABLE result_dialogue ADD COLUMN rank_limit INTEGER DEFAULT 0')


def acknowledge_page(tasks,delivery):
    _db(tasks)
    with tasks.db() as db:
        db.execute('UPDATE result_dialogue SET cursor=end_cursor,pending=NULL WHERE session_id=? AND task_id=? AND pending=?',
                   (delivery['session_id'],delivery['task_id'],delivery['token']))


def saved_result_turn(text,tasks,session_id='voice',commit=True):
    request=read_request(text)
    if request is None:return None
    _db(tasks)
    jobs=[j for j in tasks.list() if j.get('contract',{}).get('session_id','voice')==session_id]
    current=tasks.current(session_id)
    if current and current.get('contract',{}).get('session_id','voice')!=session_id:current=None
    with tasks.db() as db:selection=db.execute('SELECT * FROM result_dialogue WHERE session_id=?',(session_id,)).fetchone()
    job=current or next((j for j in jobs if selection and j['task_id']==selection['task_id']),None)
    if request.intent=='next' and selection:
        job=next((j for j in jobs if j['task_id']==selection['task_id']),job)
    if request.previous:
        finished=[j for j in jobs if j['state'] in {'completed','partial'} and isinstance(j.get('result'),dict)]
        job=next((j for j in finished if not current or j['task_id']!=current['task_id']),None) if 'previous' in text.casefold() else next(iter(finished),None)
    if request.label:
        terms=set(request.label.split())-{'the','that','last','previous','my'}
        matches=[j for j in jobs if terms & set(re.findall(r'\w+',j['objective'].casefold()))]
        if len(matches)==1:job=matches[0]
        elif matches:
            best=sorted(matches,key=lambda j:len(terms & set(re.findall(r'\w+',j['objective'].casefold()))),reverse=True)
            job=best[0] if len(terms & set(best[0]['objective'].casefold().split()))>len(terms & set(best[1]['objective'].casefold().split())) else None
    if not job:
        return {'status':'needs_clarification','answer':'No saved result is selected for this session. Which completed task do you mean?',
                'citations':[],'method':'saved_result_read'}
    base={'task_id':job['task_id'],'method':'saved_result_read','citations':[],
          'request':{**asdict(request),'session_id':session_id,'antecedent_task':job['task_id']}}
    result=job.get('result')
    if job['state'] not in {'completed','partial'} or not isinstance(result,dict):
        return {**base,'status':'not_ready','answer':'That task is '+job['state']+'. No completed answer is available yet.'+
                (' '+job['error'] if job.get('error') else '')}
    if job['kind']=='dataset_publish' and isinstance(result.get('analysis_result'),dict):
        result=result['analysis_result']
    elif job['kind']!='analysis':
        from app.task_results import result_text
        result={'answer':result_text(job,tasks.path.parent.parent)}
    digest=hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
    view=result_view(result)
    rank_limit=request.count if request.intent=='rank' else (
        selection['rank_limit'] if request.intent=='next' and selection and selection['task_id']==job['task_id'] and selection['digest']==digest else 0)
    if rank_limit:
        ranked=[u for u in view['units'] if u.get('ranked')]
        if not ranked:
            return {**base,'status':'needs_clarification','answer':'This saved result does not contain a ranking. Please specify a new ranking calculation.'}
        view={**view,'units':ranked[:rank_limit]}
    start=(selection['cursor'] if selection and selection['task_id']==job['task_id'] and selection['digest']==digest else 0) if request.intent=='next' else 0
    size=min(request.count,10) if request.intent in {'rank','correction'} else 3
    rendered=page(view,start,size);token=uuid.uuid4().hex
    if rank_limit and len(ranked)<rank_limit:
        rendered['speech']='This saved result contains only '+str(len(ranked))+' ranked rows. '+rendered['speech']
    with tasks.db() as db:
        db.execute('INSERT OR REPLACE INTO result_dialogue VALUES(?,?,?,?,?,?,?)',
                   (session_id,job['task_id'],digest,start,token,rendered['end'],rank_limit))
    delivery={'session_id':session_id,'task_id':job['task_id'],'token':token}
    if commit:acknowledge_page(tasks,delivery)
    return {**base,'status':'partial' if job['state']=='partial' else 'supported','answer':rendered['speech'],'speech':rendered['speech'],
            'canonical_result':view,'page':rendered,'delivery':delivery}
