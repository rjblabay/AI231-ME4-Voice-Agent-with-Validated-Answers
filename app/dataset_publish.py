"""Durable calculate -> CSV -> publish -> readback, bound to the user's turn."""
import hashlib,json,re,uuid
from app import remote_repositories as remote
from app.dataset_export import export_result
from app.dataset_upload import upload_files


def root():
    from app.import_pipeline import ROOT
    return ROOT


def normalize_name(text):
    text=re.sub(r'([a-zA-Z]+)\s+(\d+)',r'\1\2',text)
    return re.sub(r'[^a-z0-9]+','-',text.casefold()).strip('-')


def _table(tasks):
    with tasks.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS publication_intents(session_id TEXT PRIMARY KEY,data TEXT)')


def _save(tasks,session,intent):
    _table(tasks)
    with tasks.db() as db:db.execute('INSERT OR REPLACE INTO publication_intents VALUES(?,?)',(session,json.dumps(intent)))


def _last(tasks,session):
    _table(tasks)
    with tasks.db() as db:row=db.execute('SELECT data FROM publication_intents WHERE session_id=?',(session,)).fetchone()
    return json.loads(row[0]) if row else None


def _owned(tasks,session):return [j for j in tasks.list() if j.get('contract',{}).get('session_id','voice')==session]


def publication_status(text,tasks,session):
    normal=' '.join(re.findall(r"[a-z0-9']+",text.casefold()))
    status=normal in {'where is it','where is it now','is it done','have you finished','what are you waiting for'} or (
        re.search(r'\b(?:where|status|progress|finished|cannot see|can t see|can\x27t see|not see|did you upload)\b',normal)
        and re.search(r'\b(?:dataset|data set|hugging face|huggingface|github|upload|repository|repo)\b',normal))
    if not status:return None
    intent=_last(tasks,session)
    if not intent:
        if re.search(r'\b(?:hugging\s*face|dataset|data set)\b',normal) and 'where' in normal:
            return 'No verified dataset upload is recorded for this session. A completed GitHub task is not proof of a Hugging Face upload.'
        return None
    service='Hugging Face' if intent['service']=='huggingface' else 'GitHub'
    if not intent.get('task_id'):
        return service+' upload was not queued. '+intent.get('error','Please provide the dataset repository name.')
    job=tasks.get(intent['task_id']);result=job.get('result') or {}
    if job['state']=='completed' and result.get('verified') and result.get('url'):
        return 'Verified '+service+' dataset: '+result['url']+'. '+str(result.get('row_count',0))+' CSV rows. Revision: '+result['revision']+'.'
    if job['state']=='failed':return service+' upload failed at '+str(job.get('stage') or 'execution')+'. '+str(job.get('error') or 'No remote upload has been verified.')
    return service+' dataset upload is '+job['state']+' at '+str(job.get('stage') or 'waiting for the worker')+'. It is not verified complete.'


def publish_turn(text,tasks,session='voice'):
    status=publication_status(text,tasks,session)
    if status is not None:return status
    old=_last(tasks,session)
    service='huggingface' if re.search(r'\bhugging\s*face\b',text,re.I) else 'github' if re.search(r'\bgithub\b',text,re.I) else None
    action=re.search(r'\b(?:upload|push|publish|send)\b',text,re.I)
    if not (service and action):
        if old and old.get('needs_name') and len(text)<120 and not re.search(r'\b(?:hey|hello|yes|no|stop|what|where|calculate|weather|play)\b',text,re.I):
            text=old['authorization']+' named '+text;service=old['service'];action=re.search(r'\b(?:upload|push|publish|send)\b',text,re.I)
        else:return None
    if re.search(r"\b(?:don't|do not|never|how to|how do|how can|example)\b",text,re.I):return None
    if not re.search(r'\b(?:saved?|results?|summary|calculate|group|compute|inventory|csv|dataset|data set)\b',text,re.I):return None
    if re.search(r'\S+\.(?:csv|zip|json|parquet)\b|\bfolder\b',text,re.I):return None
    intent={'service':service,'authorization':text,'private':not bool(re.search(r'\bpublic\b',text,re.I))}
    if re.search(r'\bprivate\b',text,re.I) and not intent['private']:
        intent['error']='The request mentions both public and private. Specify the dataset visibility.';_save(tasks,session,intent);return intent['error']
    named=re.search(r'\b(?:named|called|title(?: it)?|titled|name it)\s+[\"\x27]?(.+)',text,re.I)
    name=named[1].strip(' .!?\"\x27') if named else ''
    if not name:
        for j in _owned(tasks,session):
            if j['kind']=='repository_change' and j['payload'].get('repository'):
                previous=j['payload']['repository'].split('/')[-1]
                if normalize_name(previous) in normalize_name(text) or re.search(r'\bthat\b',text,re.I):name=previous;break
    if not name:
        intent.update(needs_name=True,error='Name the dataset repository; the saved result can be exported as CSV.')
        _save(tasks,session,intent);return intent['error']
    try:
        if '/' in name:
            owner,slug=name.split('/',1);slug=normalize_name(slug)
            if not remote.NAME.fullmatch(owner):raise ValueError('Invalid repository owner.')
        else:
            owner=remote.hf().whoami()['name'] if service=='huggingface' else remote.github('/user')['login']
            slug=normalize_name(name)
        if not remote.NAME.fullmatch(slug):raise ValueError('Use a dataset name of 1 to 96 letters, digits, hyphens or underscores.')
        repository=owner+'/'+slug;intent['repository']=repository
        before=text[:action.start()]
        calculation=re.split(r'\b(?:save|export)\b',before,maxsplit=1,flags=re.I)[0].strip(' ,.;') if re.search(r'\b(?:calculate|compute|group)\b',before,re.I) else ''
        payload={**intent,'session_id':session,'calculation':calculation,'source_task_id':''}
        if calculation:
            from app.collections import Collections
            from app.analysis_scope import bind_request
            store=Collections(root()/'data/collections');cid=store.resolve(session_id=session)
            source=store.status(cid)
            if not source['index_caught_up']:raise ValueError('The source index is still catching up.')
            payload['collection_id']=cid;payload['request_scope']=bind_request(calculation,source).to_dict()
        else:
            candidates=[j for j in _owned(tasks,session) if j['kind']=='analysis' and j['state']=='completed' and isinstance(j.get('result'),dict)]
            if not candidates:raise ValueError('No completed calculation result is available to export.')
            source=candidates[0]
            if source['result'].get('partial') or source['result'].get('missing'):raise ValueError('The saved calculation is incomplete.')
            payload['source_task_id']=source['task_id']
            payload['source_result_sha256']=hashlib.sha256(json.dumps(source['result'],sort_keys=True).encode()).hexdigest()
        job=tasks.create('dataset_publish','Publish '+service+' dataset '+repository,payload,
            contract={'session_id':session,'authorization':text,'goal':text,'scope':{'service':service,'repository':repository,'repo_type':'dataset','private':intent['private']},
                      'limits':{'max_steps':16,'max_attempts':1},'done_when':['actual CSV exported','requested visibility verified','remote bytes match local files','URL and revision recorded']})
        tasks.bind(session,job['task_id']);intent['task_id']=job['task_id'];_save(tasks,session,intent)
        return 'I queued the '+('private' if intent['private'] else 'public')+' '+('Hugging Face' if service=='huggingface' else 'GitHub')+' dataset upload to '+repository+'. I will report its verified URL or failure.'
    except Exception as exc:
        from app.task_engine import TaskFailure
        error=str(exc) if isinstance(exc,(ValueError,TaskFailure)) else 'The account or export could not be prepared ('+type(exc).__name__+').'
        intent['error']=error;_save(tasks,session,intent)
        return 'Dataset upload was not queued. '+error


def dataset_job(context,payload):
    from app.task_engine import TaskFailure
    directory=root()/'data/dataset-exports'/context.task_id
    if payload.get('calculation'):
        from app.analysis_execution import execute_analysis
        analysis=context.step('calculate_dataset_source',lambda:execute_analysis(payload['calculation'],payload['collection_id'],
            directory=directory/'calculation',scope=payload['request_scope']))
    else:
        source=context.tasks.get(payload['source_task_id'])
        if source.get('contract',{}).get('session_id','voice')!=payload['session_id']:raise TaskFailure('verification')
        analysis=source['result']
        if hashlib.sha256(json.dumps(analysis,sort_keys=True).encode()).hexdigest()!=payload['source_result_sha256']:raise TaskFailure('conflict')
    try:
        files=context.step('export_csv',lambda:export_result(analysis,directory,payload['repository'].split('/')[-1]))
    except ValueError as exc:
        context.tasks.event(context.task_id,'export_csv','rejected',str(exc)[:300]);raise TaskFailure('verification') from None
    saved=context.tasks.get(context.task_id)['checkpoints']
    if 'remote_write_started' in saved and 'remote_readback_verified' not in saved:raise TaskFailure('uncertain')
    context.step('remote_write_started',lambda:True)
    try:
        result=context.step('remote_readback_verified',lambda:upload_files(payload['service'],payload['repository'],payload['private'],files))
    except ValueError as exc:
        context.tasks.event(context.task_id,'remote_readback_verified','rejected',str(exc)[:300]);raise TaskFailure('verification') from None
    expected={f['path']:f['sha256'] for f in files}
    actual={f.get('path'):f.get('sha256') for f in result.get('files',[])}
    if not result.get('verified') or not result.get('revision') or not result.get('url') or actual!=expected:raise TaskFailure('verification')
    return {**result,'row_count':sum(f.get('rows',0) for f in files),'analysis_result':analysis,
            'export_directory':str(directory),'speech':'Dataset upload verified: '+result['url']+'.'}
