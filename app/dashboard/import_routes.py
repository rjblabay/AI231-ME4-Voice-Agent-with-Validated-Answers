"""Loopback dashboard endpoints for resumable file preparation."""
import asyncio
import json
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from app.import_pipeline import Imports, CHUNK
from app.task_engine import Tasks

router = APIRouter()


class Upload(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')


def allowed(request):
    if request.headers.get('x-me3-dashboard') != '1':
        raise HTTPException(403, 'Dashboard request required')


def status(import_id):
    store = Imports()
    item = store.status(import_id)
    try:
        job = Tasks(store.root.parent / 'tasks/tasks.sqlite3').get(import_id)
        item.update(task_state=job['state'], task_stage=job['stage'], error=job['error'])
    except ValueError:
        pass
    failure = store.folder(import_id) / 'failure.json'
    if failure.exists(): item['error'] = json.loads(failure.read_text())['error']
    from app.document_pipeline import Documents, job_id
    extraction = Documents().summary(import_id)
    found_job = False
    try:
        job = Tasks(store.root.parent / 'tasks/tasks.sqlite3').get(job_id(import_id))
        extraction.update(task_id=job['task_id'], task_state=job['state'], error=job['error'])
        found_job = True
    except ValueError: pass
    if extraction['files'] or found_job:
        item['extraction'] = extraction
    from app.collections import Collections
    try:
        collection = Collections().status(import_id)
        item.update(collection=collection,indexed=collection['indexed'],class_ready=collection['class_ready'])
    except ValueError: pass
    return item


class ExtractionControl(BaseModel):
    action: str = Field(pattern=r'^(pause|resume|cancel)$')


@router.post('/api/imports/{import_id}/extraction')
def start_extraction(import_id: str, request: Request):
    allowed(request)
    from app.document_pipeline import enqueue
    try: return enqueue(import_id)
    except ValueError as exc: raise HTTPException(409, str(exc)) from None


@router.post('/api/imports/{import_id}/extraction/control')
def control_extraction(import_id: str, body: ExtractionControl, request: Request):
    allowed(request)
    from app.document_pipeline import job_id
    try: return Tasks(Imports().root.parent / 'tasks/tasks.sqlite3').control(job_id(import_id), body.action)
    except ValueError as exc: raise HTTPException(409, str(exc)) from None


@router.get('/imports', response_class=HTMLResponse)
def imports_page():
    return (Path(__file__).parent / 'static/imports.html').read_text()


@router.get('/api/imports')
def list_imports():
    return {'imports': Imports().list()}


@router.post('/api/imports')
def create_upload(body: Upload, request: Request):
    allowed(request)
    try: return Imports().create(**body.model_dump())
    except ValueError as exc: raise HTTPException(400, str(exc)) from None


@router.get('/api/imports/{import_id}')
def import_status(import_id: str):
    try: return status(import_id)
    except ValueError as exc: raise HTTPException(404, str(exc)) from None


@router.put('/api/imports/{import_id}/chunks')
async def upload_chunk(import_id: str, offset: int, request: Request):
    allowed(request)
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > CHUNK: raise HTTPException(413, 'Chunk exceeds size limit')
        data.extend(block)
    try: return await asyncio.to_thread(Imports().chunk, import_id, offset, bytes(data))
    except ValueError as exc: raise HTTPException(409, str(exc)) from None


@router.post('/api/imports/{import_id}/complete', status_code=202)
def finish_upload(import_id: str, request: Request):
    allowed(request)
    try: return Imports().enqueue(import_id)
    except ValueError as exc: raise HTTPException(409, str(exc)) from None


@router.post('/api/imports/{import_id}/reset')
def reset_upload(import_id: str, request: Request):
    allowed(request)
    try: return Imports().reset(import_id)
    except ValueError as exc: raise HTTPException(409, str(exc)) from None
