"""Isolated production voice replay: real routing/tasks, fake transport, no network."""
import asyncio
from contextlib import ExitStack
import json,os,uuid
from pathlib import Path
from unittest.mock import patch
from app.live_voice import conversation
from app.task_engine import Tasks,task_notice
from app.memory.conversation import ConversationMemory


class Playback:
    async def start(self):return 1
    async def write(self,*args):pass
    async def finish(self,*args):pass
    async def cancel(self,*args):pass


class Replay:
    def __init__(self,root,session='replay'):
        self.root=Path(root);self.session=session;self.trace=[];self.spoken=[];self.state={'playing':False}
        self.tasks=Tasks(self.root/'data/tasks/tasks.sqlite3')
        self.handlers={};self.calls=[];self.agent=None
        self.memory=ConversationMemory(self.root/'memory.sqlite3',session_id=session)

    def seed(self,result,question='Rank products by shortage',state='completed',session=None):
        job=self.tasks.create('analysis',question,{'question':question},contract={'session_id':session or self.session})
        with self.tasks.db() as db:
            db.execute('UPDATE tasks SET state=?,result=? WHERE id=?',(state,json.dumps(result),job['task_id']))
        self.tasks.bind(session or self.session,job['task_id'])
        return job['task_id']

    async def turn(self,text,notification=None):
        start=len(self.spoken);fallback=[];before=[j['task_id'] for j in self.tasks.list()]
        class Agent:
            async def process_task(self,*args,**kwargs):
                fallback.append(True);return 'UNEXPECTED GENERAL MODEL ROUTE'
        async def tool(client,name,arguments):
            if name=='tts_stream_start':self.spoken.append(arguments['text']);return {'stream_id':'s'}
            if name=='tts_stream_next':return {'status':'done'}
            self.calls.append((name,arguments))
            if name in self.handlers:return self.handlers[name](arguments)
            raise AssertionError('Unexpected tool: '+name)
        class Client:
            def __init__(self,*args,**kwargs):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
        error=None
        with ExitStack() as stack:
            for module in ('live_voice','analysis_execution','import_pipeline','document_pipeline','collections','goals'):
                stack.enter_context(patch('app.'+module+'.ROOT',self.root))
            stack.enter_context(patch.dict(os.environ,{'OLLAMA_API_KEY':''}))
            stack.enter_context(patch('socket.socket.connect',side_effect=AssertionError('Replay forbids network')))
            stack.enter_context(patch('app.live_voice.tool',tool))
            stack.enter_context(patch('app.live_voice.Client',Client))
            stack.enter_context(patch('app.live_voice.dashboard_event'))
            try:
                await conversation(self.agent or Agent(),None,Playback(),None,None,'v',transcript=text,
                    notification=(self.tasks,notification) if notification else None,
                    output_state=self.state,conversation_memory=self.memory)
            except Exception as exc:error=repr(exc)
        jobs=self.tasks.list()
        self.trace.append({'trace_id':uuid.uuid4().hex,'transcript':text,'before':before,
            'tasks':[{'id':j['task_id'],'question':j['objective'],'state':j['state'],'contract':j['contract'],
                      'result':j['result']} for j in jobs],
            'spoken':self.spoken[start:],'general_fallback':bool(fallback),'error':error})
        return ' '.join(self.spoken[start:])

    def save(self,label):
        target=os.environ.get('ME4_REPLAY_TRACE_DIR')
        if target:
            directory=Path(target);directory.mkdir(parents=True,exist_ok=True)
            (directory/(label+'.json')).write_text(json.dumps(self.trace,indent=2))


def ranked_result(count=5):
    rows=[{'Product':'Product '+str(i),'Shortage':str(10-i),'Supplier':'Supplier '+str(i),'Lead Time (days)':str(i)} for i in range(1,count+1)]
    return {'verified':True,'status':'supported','partial':False,'question':'Rank products by shortage',
        'answer':'\n'.join(str(r) for r in rows),'missing':[],
        'outputs':[{'action':'table','plan':{'query':{'source':'stock','order_by':[{'column':'Shortage','direction':'desc'}],'limit':count}},
                    'result':{'rows':rows,'total_output_rows':20,'matched_rows':20,'truncated':True}}],
        'inputs':{'stock':{'source':'Fixture Inventory.xlsx, sheet Stock'}}}
