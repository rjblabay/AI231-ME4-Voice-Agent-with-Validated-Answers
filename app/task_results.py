"""Render actual saved task selections and deliverables without model inference."""
import hashlib
import json
import re
from pathlib import Path


def recorded_results(text,tasks,session_id):
    jobs=[j for j in tasks.list() if j.get('contract',{}).get('session_id','voice')==session_id]
    with tasks.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS task_views(session_id TEXT PRIMARY KEY,ids TEXT)')
        row=db.execute('SELECT ids FROM task_views WHERE session_id=?',(session_id,)).fetchone()
        if re.search(r'\bresults?\b',text,re.I):
            ids=json.loads(row[0]) if row else ([tasks.current(session_id)['task_id']] if tasks.current(session_id) else [])
            chosen=[j for j in jobs if j['task_id'] in ids]
            return '\n'.join(result_text(j,tasks.path.parent.parent) for j in chosen) or 'There is no saved task result selected for this session.'
        active=[j for j in jobs if j['state'] in {'queued','running','waiting_retry','paused','pausing','verifying'}]
        partial=[j for j in jobs if j['state']=='partial']
        chosen=(active+partial)[:8]
        db.execute('INSERT OR REPLACE INTO task_views VALUES(?,?)',(session_id,json.dumps([j['task_id'] for j in chosen])))
    parts=[f"{j['objective']}: {j['state']}"+(f", stage {j['stage']}" if j.get('stage') else '')+'.' for j in active[:8]]
    if not active:parts.append('No tasks are currently queued or running.')
    if partial:parts.append(f'{len(partial)} saved partial results have coverage limits; these are not running tasks.')
    return ' '.join(parts)


def result_text(job,data_root):
    result=job.get('result')
    lead=job['objective']+': '
    if not isinstance(result,dict):return lead+'no saved result yet. State: '+job['state']+'.'
    if job['kind']=='analysis' and isinstance(result.get('outputs'),list):
        from app.analysis_speech import summarize_result
        return lead+summarize_result(result)
    if result.get('speech'):return lead+str(result['speech'])
    if result.get('answer'):return lead+str(result['answer'])
    for key in ('report','artifact','path'):
        value=result.get(key)
        if not isinstance(value,str):continue
        path=Path(value).resolve();root=Path(data_root).resolve()
        if not path.is_relative_to(root) or path==root or not path.is_file():continue
        raw=path.read_bytes()
        if len(raw)>2_000_000:return lead+'the saved result is too large to read aloud; open it in the dashboard.'
        expected=result.get('sha256')
        if expected and hashlib.sha256(raw).hexdigest()!=expected:return lead+'the saved result changed and cannot be verified.'
        return lead+raw.decode('utf-8',errors='replace')[:1800]
    if job['kind']=='document_extract':
        return lead+f"{result.get('completed_units',0)} units extracted, {result.get('gap_count',0)} coverage gaps."
    return lead+json.dumps(result,ensure_ascii=False)[:800]
