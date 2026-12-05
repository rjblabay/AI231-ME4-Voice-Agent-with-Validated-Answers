"""Bounded multi-source QA with a mandatory pre-speech verification gate."""
from datetime import datetime,timezone
import hashlib
import json
import os
import re
import time
import uuid
from urllib.parse import urlparse

from app.answer_composer import compose,expansion_only
from app.answer_retrieval import retrieve,words,window
from app.answer_context import resolve as resolve_context,subject
from app.grounded_qa import GroundedQA,_location,_quality

FOLLOW={'say that again','repeat that','repeat your last answer','what did you just say',
        'what page was that','what line was that','where was that','explain that','explain it','tell me more','what about it'}


class AnswerService:
    def __init__(self,store,model_call=None,web_search=None):
        self.store=store;self.model_call=model_call
        self.model_enabled=model_call is not None or bool(os.environ.get('OLLAMA_API_KEY'))
        self.web=web_search if web_search is not None else bool(os.environ.get('OLLAMA_API_KEY'))
        with store.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS grounded_answers(session_id TEXT PRIMARY KEY,scope TEXT,preferred TEXT,result TEXT);
            CREATE TABLE IF NOT EXISTS web_evidence(id TEXT PRIMARY KEY,data TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS answer_scope(session_id TEXT PRIMARY KEY,mode TEXT);
            CREATE TABLE IF NOT EXISTS answer_requests(session_id TEXT PRIMARY KEY,ticket TEXT);
            ''')

    def read(self,eid):
        if not eid.startswith('web-'):return self.store.read(eid)
        with self.store.db() as db:row=db.execute('SELECT data,expires FROM web_evidence WHERE id=?',(eid,)).fetchone()
        if not row or row['expires']<time.time():raise ValueError('Web evidence snapshot expired')
        return json.loads(row['data'])

    def verify_claims(self,claims,collection_id=''):
        valid=bool(claims);checks=[]
        for claim in claims:
            try:
                source=self.read(claim['evidence_id']);quote=claim['quote']
                ok=bool(isinstance(quote,str) and quote.strip() and quote in source['text'])
                if collection_id and source['collection_id']!=collection_id:ok=False
                if claim.get('generation') is not None and claim['generation']!=source['generation']:ok=False
            except (KeyError,ValueError,TypeError):ok=False
            checks.append({'valid':ok});valid=valid and ok
        return {'valid':valid,'claims':checks,'method':'current_source_exact_quotes'}

    def forget(self,session):
        with self.store.db() as db:
            db.execute('DELETE FROM grounded_answers WHERE session_id=?',(session,))
            db.execute('INSERT OR REPLACE INTO answer_requests VALUES(?,?)',(session,uuid.uuid4().hex))

    def web_evidence(self,question):
        from app.research_sources import search_sources,fetch_source,public_addresses
        search=self.web if callable(self.web) else search_sources
        results=search(question)[:3];evidence=[]
        for item in results[:3]:
            if len(evidence)>=2:break
            try:
                url=item['url'];public_addresses(url)
            except (KeyError,ValueError,OSError,TimeoutError):continue
            kind='page';fetch_error=None
            try:
                page=fetch_source(url,redirects=2)
                url=page.get('resolved_url',url)
                if not page['text']:continue
            except (KeyError,ValueError,OSError,TimeoutError) as exc:
                # Search excerpts remain attributable evidence when a publisher
                # blocks automated page reads. They are never represented as a
                # fetched full page and still pass exact-quote + semantic checks.
                snippet=item.get('content','')
                if not isinstance(snippet,str) or not snippet.strip():continue
                page={'text':snippet[:2400]};kind='search_excerpt';fetch_error=type(exc).__name__
            raw=page['text'];wanted=set(words(question))
            # Select a contiguous relevant passage rather than sending only a
            # site's navigation/header to the answering model.
            offsets=range(0,min(len(raw),80000),1600)
            best=max(offsets,key=lambda i:len(wanted & set(words(raw[i:i+2400]))),default=0)
            text=raw[max(0,best-300):best+7700];stamp=datetime.now(timezone.utc).isoformat()
            eid='web-'+hashlib.sha256((url+text+stamp[:13]).encode()).hexdigest()[:32]
            e={'id':eid,'collection_id':'web','generation':hashlib.sha256(text.encode()).hexdigest()[:24],
               'kind':'text','text':text,'data':{},'locator':{'url':url,'source_path':item.get('title',urlparse(url).hostname),
               'retrieved_at':stamp,'published':page.get('published'),'evidence_kind':kind,'fetch_error':fetch_error}}
            with self.store.db() as db:db.execute('INSERT OR REPLACE INTO web_evidence VALUES(?,?,?)',(eid,json.dumps(e),time.time()+3600))
            evidence.append(e)
        return evidence

    def answer(self,question,collection_id='',session_id='voice',scope=None):
        ticket=uuid.uuid4().hex;started=time.monotonic()
        with self.store.db() as db:db.execute('INSERT OR REPLACE INTO answer_requests VALUES(?,?)',(session_id,ticket))
        result=self._answer(question,collection_id,session_id,scope)
        result.setdefault('question',question)
        if result['status']=='supported' and result.get('claims'):
            result.setdefault('subject',subject(question,result['claims']))
        result.setdefault('trace',{})['seconds']=round(time.monotonic()-started,3)
        try:preferred=self.store.resolve(collection_id,session_id)
        except ValueError:preferred=''
        with self.store.db() as db:
            current=db.execute('SELECT ticket FROM answer_requests WHERE session_id=?',(session_id,)).fetchone()
            if current and current[0]==ticket:
                db.execute('INSERT OR REPLACE INTO grounded_answers VALUES(?,?,?,?)',
                    (session_id,scope or ('collection' if collection_id else 'auto'),preferred,json.dumps(result)))
        return result

    def _answer(self,question,collection_id='',session_id='voice',scope=None):
        started=time.monotonic();scope=scope or ('collection' if collection_id else 'auto')
        trace={'searches':0,'collections':[],'model_calls':0,'scope':scope,'web_status':'not_used',
               'limits':{'collections':3,'searches_per_collection':3,'web_searches':1,'web_page_attempts':3,'model_calls':2,'model_seconds':18}}
        normalized=' '.join(re.sub(r'[^\w\s]','',question.lower()).split())
        preferred=''
        try:preferred=self.store.resolve(collection_id,session_id)
        except ValueError:
            if scope=='collection':return self.failure('Choose which collection to use.',trace,'needs_clarification')
        if normalized in FOLLOW:
            with self.store.db() as db:row=db.execute('SELECT * FROM grounded_answers WHERE session_id=?',(session_id,)).fetchone()
            if row:
                result=json.loads(row['result'])
                result={**result,'trace':trace,'cached':True,'method':'prior_evidence'}
                if preferred and row['preferred'] and preferred!=row['preferred']:
                    return self.failure('Which source or topic do you mean?',trace,'needs_clarification')
                if preferred and scope=='collection' and any(c['collection_id']!=preferred for c in result['citations']):
                    return self.failure('Which source or topic do you mean?',trace,'needs_clarification')
                if result['status']!='supported':return result
                if not self.verify_claims(result['citations'])['valid']:
                    return self.failure('Which source should I use? The previous evidence changed; please ask again.',trace,'needs_clarification')
                if re.search(r'page|line|where',normalized):
                    result={**result,'answer':'Source locations: '+ '; '.join(c.get('source_label',_location(c['locator'])) for c in result['citations']),
                            'method':'prior_evidence','speech':None}
                elif normalized.startswith(('explain','tell me more','what about')) and result.get('claims'):
                    result={**result,'answer':' '.join(c['text'] for c in result['claims']),
                            'speech':result.get('explanation_speech')}
                return result
            if preferred:return GroundedQA(self.store).answer(question,preferred,session_id)
            return self.failure('Which source or topic do you mean?',trace,'needs_clarification')
        if not normalized:return self.failure('Which topic do you mean?',trace,'needs_clarification')
        if re.match(r'\s*(?:(?:what is|calculate|find|give me) (?:the )?)?(?:sum|total|average|median|mean) (?:of|for|in)\b',question,re.I):
            return self.failure('Use the complete-table calculation tool for that aggregate, with the table and column specified.',trace)
        if scope not in ('auto','collection'):return self.failure('Use auto or collection scope.',trace,'needs_clarification')
        from app.answer_binding import local_binding
        binding=local_binding(self.store,preferred,question) if preferred and scope=='auto' else None
        if binding:trace['source_binding']={'collection_id':preferred,'reason':binding}
        with self.store.db() as db:
            prior=db.execute('SELECT result FROM grounded_answers WHERE session_id=?',(session_id,)).fetchone()
        previous=json.loads(prior[0]) if prior else None
        context=resolve_context(question,previous)
        reusable=bool(context['reuse'] and previous and self.verify_claims(previous.get('citations',[]))['valid'])
        if reusable and scope=='collection':
            reusable=all(c['collection_id']==preferred for c in previous['citations'])
        if context['reference'] and not reusable:
            return self.failure('Which person or topic do you mean? Please name it so I can check current sources.',trace,'needs_clarification')
        if reusable:question=context['query'];trace['resolved_question']=question
        ids=[preferred] if preferred else []
        if scope=='auto' and not binding:ids=self.store.route(question,preferred,3)
        evidence=[];retrievals=[]
        for cid in ids[:3]:
            if trace['searches']>=9:break
            found=retrieve(self.store,cid,question)
            trace['searches']+=found['searches'];trace['collections'].append(cid);retrievals.append(found)
            for e in found['evidence']:
                if not _quality(e)[0] and e['id'] not in {r['id'] for r in evidence}:evidence.append(e)
        if reusable:
            for claim in previous['citations'][:6]:
                if claim['evidence_id'] in {e['id'] for e in evidence}:continue
                current_evidence=window(self.read(claim['evidence_id']),question)
                evidence.append(current_evidence)
        current=bool(re.search(r'\b(latest|current|today|yesterday|this week|this month|recent news)\b',question,re.I))
        private=bool(re.search(r'\b(my|our|private|internal|confidential|uploaded|password|secret)\b',question,re.I))
        private=private or bool(binding)
        # Never send a subject learned from local documents to public search.
        private=private or bool(reusable and any(c['collection_id']!='web' for c in previous['citations']))
        needs_web=not evidence or current or bool(reusable and any(c['collection_id']=='web' for c in previous['citations']))
        remote=[]
        if scope=='auto' and needs_web and private:
            trace['web_status']='private_question_not_searched'
        if scope=='auto' and needs_web and self.web and not private:
            trace['searches']+=1
            try:
                remote=self.web_evidence(question);evidence=remote+evidence if current else evidence+remote
                trace['web_status']='fetched' if remote else 'no_usable_pages'
            except Exception as exc:trace['web_status']=type(exc).__name__
        if current and scope=='auto' and not remote:
            return self.failure('I need current source evidence for that answer, but could not obtain it.',trace)
        # A preferred document must not occupy the entire context budget and
        # silently hide another collection that actually answers the question.
        buckets=[]
        order=list(dict.fromkeys(list(trace['collections'])+[e['collection_id'] for e in evidence]))
        if current and remote:order=['web']+list(trace['collections'])
        for source in order:
            bucket=[e for e in evidence if e['collection_id']==source]
            if bucket:buckets.append(bucket)
        evidence=[bucket[position] for position in range(12) for bucket in buckets if position<len(bucket)][:12]
        # Keep the full context/model payload bounded across collections too.
        selected=[];size=0
        for e in evidence:
            e=window(e,question)
            if size+len(e['text'])>18000:continue
            selected.append(e);size+=len(e['text'])
        evidence=selected
        from app.relationship_answers import lookup as relationship_lookup
        relation=relationship_lookup(question,self.store,evidence)
        if relation and (relation['status']!='supported' or self.verify_claims(relation['citations'])['valid']):
            relation['trace']=trace
            return relation
        from app.record_answers import lookup as record_lookup
        exact=record_lookup(question,evidence)
        if exact and self.verify_claims(exact['citations'])['valid']:
            exact['trace']=trace
            return exact
        if not evidence:
            # Preserve exact table-cell lookups and established source QA when
            # no prose was found. No unsupported general answer is substituted.
            if preferred:
                result=GroundedQA(self.store).answer(question,preferred,session_id)
                if result['status']=='supported':
                    result.update(trace=trace,answer_style='extractive',verification='exact_quote_only')
                    return result
            return self.failure('I could not find reliable supporting evidence in the available sources.',trace)
        if self.model_enabled:
            reserve_web=scope=='auto' and self.web and not private and trace['web_status']=='not_used'
            try:result=compose(question,evidence,self.model_call,seconds=8 if reserve_web else 18)
            except Exception as exc:result={'status':'insufficient_evidence','reason':type(exc).__name__,'model_calls':0}
            trace['model_calls']=result['model_calls']
            # Recover a failed multi-subject answer by solving its parts through
            # the same retrieval and verification pipeline. No unverified merge.
            comparison=bool(re.search(r'\b(?:difference between|compare|comparison|versus|vs)\b',question,re.I))
            subjects=list(dict.fromkeys(re.findall(r'\b[A-Z][A-Z0-9-]{1,12}\b',question))) if comparison else []
            if result['status']=='insufficient_evidence' and 2<=len(subjects)<=3:
                parts=[]
                for name in subjects:
                    part=AnswerService(self.store,self.model_call,web_search=False if private else self.web).answer(
                        'How does '+name+' work?',
                        collection_id,session_id+'-part-'+name,scope)
                    if part.get('claims'):
                        part={**part,'claims':[c for c in part['claims'] if not expansion_only(c['text'],name)]}
                        if not part['claims']:part={**part,'status':'insufficient_evidence'}
                    parts.append(part)
                    detail=part.get('trace',{})
                    trace['model_calls']+=detail.get('model_calls',0)
                    trace['searches']+=detail.get('searches',0)
                    trace['collections']=list(dict.fromkeys(trace['collections']+detail.get('collections',[])))
                trace['recovery']='decompose_and_verify_each_subject'
                trace['parts']=[{'subject':name,'status':part['status'],'reason':part.get('trace',{}).get('composition')} for name,part in zip(subjects,parts)]
                trace['limits']['collections']=9
                trace['limits']['model_calls']=14
                trace['limits']['model_seconds']=96
                trace['limits']['searches']=39
                if all(part['status']=='supported' and part.get('claims') for part in parts):
                    claims=[part['claims'][0] for part in parts]
                    used={s['evidence_id'] for claim in claims for s in claim['supports']}
                    citations=[c for part in parts for c in part['citations'] if c['evidence_id'] in used]
                    result={'status':'supported','answer':' '.join(c['text'] for c in claims),'claims':claims,
                            'citations':citations,'verification':'decomposed_verified_parts','model_calls':trace['model_calls']}
            if (result['status']=='insufficient_evidence' and scope=='auto' and self.web and not private
                    and trace['web_status']=='not_used' and trace.get('recovery')!='decompose_and_verify_each_subject'):
                # One recovery attempt. A related passage is not proof that it
                # answers the requested fact; do not terminate on word overlap.
                trace['searches']+=1;trace['recovery']='targeted_web_after_local_verification_failure'
                try:remote=self.web_evidence(question)
                except Exception as exc:remote=[];trace['web_status']=type(exc).__name__
                else:trace['web_status']='fetched' if remote else 'no_usable_pages'
                if remote:
                    candidates=[window(e,question) for e in remote]+evidence[:4]
                    evidence=[];size=0
                    for item in candidates:
                        if size+len(item['text'])>18000:continue
                        evidence.append(item);size+=len(item['text'])
                    result=compose(question,evidence,self.model_call,seconds=18)
                    trace['model_calls']+=result['model_calls']
                    trace['limits']['model_calls']=4
                    trace['limits']['model_seconds']=26
            trace['composition']=result.get('reason',result.get('verification'))
            if result['status']=='conflicting_evidence':
                failure=self.failure('The retrieved sources conflict. I cannot give a single definitive answer from them.',trace,'conflicting_evidence')
                failure['conflict_evidence']=[e for e in evidence if e['id'] in result.get('conflict_ids',[])]
                return failure
            if result['status']=='supported':
                citations=result['citations']
                if not self.verify_claims(citations)['valid']:
                    return self.failure('The supporting evidence changed while I checked it. Please ask again.',trace)
                for c in citations:
                    c['source_label']=c['locator'].get('url') or _location(c['locator'])
                    if c['locator'].get('evidence_kind')=='search_excerpt':c['source_label']+=' (search excerpt)'
                coverage={cid:self.store.status(cid) for cid in trace['collections']}
                result.update(method='evidence_composition',answer_style='explanation',trace=trace,coverage=coverage,
                              warnings=[],speech=None)
                spoken=[];used=[];length=0
                for claim in result['claims']:
                    spoken.append(claim['text']);length+=len(claim['text']);used.extend(s['evidence_id'] for s in claim['supports'])
                spoken_citations=[c for c in citations if c['evidence_id'] in used]
                labels=[]
                for c in spoken_citations:
                    loc=c['locator']
                    label=urlparse(loc['url']).hostname if loc.get('url') else _location(loc)
                    if loc.get('evidence_kind')=='search_excerpt':label+=' (search excerpt)'
                    if loc.get('page'):
                        title=str(loc.get('source_title') or loc.get('source_path','source')).rsplit('/',1)[-1]
                        label=title.replace('_',' ')+', PDF page '+str(loc['page'])
                    if label not in labels:labels.append(label)
                result['speech']=' '.join(spoken)+' Sources: '+ '; '.join(labels)+'.'
                result['explanation_speech']=result['speech']
                # All factual text is buffered until both validation passes finish.
                result['answer']+=' Sources: '+ '; '.join(dict.fromkeys(c['source_label'] for c in citations))
                trace['seconds']=round(time.monotonic()-started,3)
                return result
            return self.failure('I found related source passages, but could not verify a clear answer to that question.',trace)
        # Provider unavailable or verification failed: use only a current literal
        # excerpt, clearly labelled, rather than an unchecked generated answer.
        if preferred:
            query=question
            if retrievals and retrievals[0]['query']:query=('What is ' if question.lower().startswith('what is') else '')+retrievals[0]['query']
            result=GroundedQA(self.store).answer(query,preferred,session_id)
            result.update(trace=trace,answer_style='extractive',verification='exact_quote_only')
            return result
        return self.failure('I found related sources, but could not verify a clear answer to that question.',trace)

    @staticmethod
    def failure(message,trace,status='insufficient_evidence'):
        return {'status':status,'answer':message,'citations':[],'warnings':[],'coverage':{},
                'method':'bounded_answer','trace':trace,'answer_style':'limitation'}
