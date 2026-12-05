"""Loopback collection, grounded-answer and table interfaces."""
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from app.collections import Collections
from app.dashboard.import_routes import allowed
from app.grounded_qa import GroundedQA
from app.table_calculations import TableCalculations
from app.answer_service import AnswerService

router=APIRouter()


class Question(BaseModel):
    question: str=Field(min_length=1,max_length=2000)
    collection_id: str=Field(default='',max_length=240)
    session_id: str=Field(default='dashboard',max_length=100)
    scope: Literal['auto','collection']='auto'


class Calculation(BaseModel):
    collection_id: str=Field(default='',max_length=240)
    session_id: str=Field(default='dashboard',max_length=100)
    table_id: str=Field(min_length=1,max_length=200)
    operation: Literal['count','sum','mean','min','max']
    column: str | int | None=None
    filters: list[dict]=Field(default_factory=list,max_length=20)
    header_mode: Literal['first_row','none']='first_row'


@router.get('/api/collections')
def collections():return {'collections':Collections().list()}


@router.get('/api/collections/{collection_id}')
def collection_status(collection_id: str):
    try:return Collections().status(collection_id)
    except ValueError as exc:raise HTTPException(404,str(exc)) from None


@router.post('/api/knowledge/ask')
def ask(body: Question,request: Request):
    allowed(request)
    from app.analysis_execution import answer_request
    return answer_request(body.question,body.collection_id,body.session_id,body.scope,Collections())


@router.post('/api/knowledge/calculate')
def calculate(body: Calculation,request: Request):
    allowed(request);store=Collections()
    try:
        cid=store.resolve(body.collection_id,body.session_id)
        return TableCalculations(store).calculate(cid,body.table_id,body.operation,body.column,body.filters,header_mode=body.header_mode)
    except ValueError as exc:raise HTTPException(409,str(exc)) from None
