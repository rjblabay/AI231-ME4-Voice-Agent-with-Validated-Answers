"""Bounded, source-derived query normalization and explanatory context retrieval."""
import re
import threading
import math
from collections import Counter
from collections import OrderedDict

_CACHE=OrderedDict()
_LOCK=threading.Lock()
STOP=set('what who where when which is are a an the how does do explain describe tell me about please define definition of meaning for can could would you of in from this that his her its their'.split())
LETTERS={'are':'r','ar':'r','and':'n','en':'n','em':'m','see':'c','sea':'c','bee':'b','dee':'d','tee':'t','pee':'p','eye':'i','ex':'x'}


def words(text):
    result=[]
    for raw in re.findall(r'[A-Za-z0-9]+',text):
        w=raw.lower()
        acronym_plural=raw.endswith('s') and raw[:-1].isupper() and len(raw)>2
        if acronym_plural or (len(w)>4 and w.endswith('s') and not w.endswith(('ss','us','is'))):w=w[:-1]
        result.append(w)
    return result


def catalog(store,cid,status):
    key=(str(getattr(store,'root',id(store))),cid,status.get('index_revision',status['generation']))
    with _LOCK:
        if key in _CACHE:return _CACHE[key]
    aliases={};priorities={};vocabulary=set();frequencies=Counter();size=0;records=0
    # A bounded local glossary pass, cached by index revision. Ordinary retrieval
    # still searches the entire FTS index if a term lies beyond this glossary pass.
    for index,e in enumerate(store.records(cid,kinds=['text'])):
        if index>=20000 or size>8_000_000:break
        text=e['text'];size+=len(text);tokens=set(words(text));vocabulary.update(tokens);frequencies.update(tokens);records+=1
        pairs=[(short,full,2) for short,full in re.findall(r'\b([A-Z][A-Z0-9]{1,9}):[ \t]*([^\n:]{3,100})',text)]
        pairs += [(short,full,1) for full,short in re.findall(r'((?:[A-Z][a-z]+[ -]){1,7}[A-Z][a-z]+)\s*\(([A-Z]{2,10})s?\)',text)]
        for short,full,priority in pairs:
            full=full.strip(' .•\t')
            if 2<=len(words(full))<=10:
                pair=(short.lower(),full)
                if priority>priorities.get(pair,0):
                    aliases.setdefault(short.lower(),{})[full]=e['id'];priorities[pair]=priority
    result={'aliases':aliases,'vocabulary':vocabulary,'frequencies':frequencies,'records':records}
    with _LOCK:
        _CACHE[key]=result
        while len(_CACHE)>8:_CACHE.popitem(last=False)
    return result


def normalize(question,terms):
    question=re.sub(r"\b(what|who|where|how)[’']s\b",r'\1 is',question,flags=re.I)
    tokens=[w for w in words(question) if w not in STOP]
    expanded=[]
    for token in tokens:
        pieces=re.findall(r'[a-z]+|[0-9]+',token)
        if token not in terms['vocabulary'] and len(pieces)>1 and all(p in terms['vocabulary'] for p in pieces):
            expanded.extend(pieces)
        else:expanded.append(token)
    tokens=expanded
    # Acronym recovery is permitted only when the selected source has that alias.
    spelling=''.join(LETTERS.get(w,w) for w in tokens)
    aliases=terms['aliases']
    if spelling.endswith('s') and spelling[:-1] in aliases:spelling=spelling[:-1]
    if spelling in aliases:return spelling,spelling,list(aliases[spelling])
    out=[];i=0
    while i<len(tokens):
        joined=None
        for count in (3,2):
            if i+count<=len(tokens):
                trial=''.join(tokens[i:i+count])
                # Mixed numeric identifiers must not be fused merely because
                # the same spelling occurs inside an unrelated email/domain.
                if all(part.isalpha() for part in tokens[i:i+count]) and trial in terms['vocabulary']:
                    joined=(trial,count);break
        if joined:out.append(joined[0]);i+=joined[1]
        else:out.append(tokens[i]);i+=1
    topic=' '.join(out)
    expansions=list(aliases.get(topic,{}))
    return topic,topic,expansions


def readable(e):
    text=e['text'].strip()
    if e['kind']!='text':return False
    if re.search(r'^\s*(?:#|>>>|import |from \w+ import |model\.|[xy]_(?:train|test))',text):return False
    if not words(text):return False
    lines=text.splitlines()
    if re.search(r'\.{3,}\s*\d+\s*$',text,re.M):return False
    return True


def window(evidence,question,limit=2500):
    """Present a query-focused exact source span instead of the first characters."""
    text=evidence['text']
    # A saved web page is already a bounded 8k passage. Retain its explanatory
    # context: an occupation/relationship may be stated before the literal query.
    if evidence.get('collection_id')=='web':limit=8000
    if len(text)<=limit:return evidence
    wanted=set(words(question))-STOP;counts=Counter(words(text))
    def score(start):
        found=set(words(text[start:start+limit]))
        return sum(1/max(1,counts[w]) for w in wanted & found)
    start=max(range(0,len(text),400),key=score)
    boundary=text.rfind('\n',0,start)
    if boundary>=0 and start-boundary<300:start=boundary+1
    end=min(len(text),start+limit)
    locator={**evidence['locator'],'excerpt_offset':start}
    if locator.get('line_start') is not None:
        locator['line_start']+=text[:start].count('\n')
        locator['line_end']=locator['line_start']+text[start:end].count('\n')
    return {**evidence,'text':text[start:end],'locator':locator}


def relevance(e,topic,expansions,definition):
    text=e['text'];low=text.lower();score=0
    compact=topic.replace(' ','')
    if re.search(r'\b'+re.escape(compact)+r's?\b',low):score+=10
    if expansions and any(x.lower() in low for x in expansions):score+=12
    if definition:
        # Introductory statements about the requested subject beat statements
        # about a subtype, implementation comparison or one experiment.
        if re.search(r'\b'+re.escape(compact)+r's?\s+(?:is|are|means|refers|uses|learn|extract)',low):score+=25
        if re.search(r'\b'+re.escape(compact)+r's?\b',low) and re.search(r'\b(?:learn|extract|process|discover|detect|predict|suitable|designed|family|feature maps)\b',low):score+=25
        if any(re.search(re.escape(x.lower())+r'\s*\('+re.escape(compact),low) for x in expansions):score+=25
        if re.search(r'(?:\w+[ -])'+re.escape(compact)+r'\s*\(',low):score-=15
        if re.search(r'\b(?:simpler than|unlike|instead of|our case|this example|in this experiment)\b',low):score-=18
        if re.search(r'\b(?:second|third|next|last) (?:artificial )?neural network|we.re now going|we are now going',low):score-=20
        if re.search(r'\b(?:transposed|bidirectional|stacked)\s+'+re.escape(compact)+r'\b',low):score-=20
    return score


def retrieve(store,cid,question,status=None):
    status=status or store.status(cid);terms=catalog(store,cid,status)
    normalized,topic,expansions=normalize(question,terms)
    empty={'query':normalized,'topic':topic,'expansions':expansions,'evidence':[],'searches':0,'characters':0}
    if not topic or all(len(w)==1 for w in topic.split()):return empty
    comparison=bool(re.search(r'\b(?:difference between|compare|comparison|versus|vs)\b',question,re.I))
    subjects=list(dict.fromkeys(re.findall(r'\b[A-Z][A-Z0-9-]{1,12}\b',question))) if comparison else []
    wanted=set(name.lower() for name in subjects) if len(subjects)>1 else set(topic.split())
    rare=sorted(wanted,key=lambda w:(not (w.isdigit() and len(w)>=2),terms['frequencies'].get(w,0) or 100000))
    targeted=rare[0] if len(rare)>2 else ''
    # Preserve a literal query too: plural normalization must not erase a
    # surname such as Reyes/Hayes from the unstemmed FTS index.
    queries=list(dict.fromkeys([normalized,*expansions,question,*([targeted] if targeted else []),*([topic+'s'] if expansions else [])]))[:3]
    if len(subjects)>1:queries=[name.lower() for name in subjects[:3]]
    candidates={};searches=0
    for query in queries:
        searches+=1
        for e in store.search(cid,query,limit=20):
            try:current=store.read(e['id'])
            except ValueError:continue
            if current['collection_id']==cid and readable(current):candidates[e['id']]=current
    definition=bool(re.match(r"\s*(?:what(?:\s+(?:is|are)|[’']s)|how|define|explain|describe|(?:can|could|would) you (?:explain|describe|define|tell me))",question,re.I))
    def score(e):
        tokens=words(e['text']);hits=wanted & set(tokens)
        specificity=sum(math.log(2+terms['records']/max(1,terms['frequencies'].get(w,1))) for w in hits)
        anchor=bool(set(rare[:1]) & hits) or any(x.lower() in e['text'].lower() for x in expansions)
        exact_role=bool(re.match(r'\s*who\b',question,re.I) and tokens and rare and tokens[0]==rare[0])
        return (anchor,exact_role,relevance(e,topic,expansions,definition)+8*specificity)
    ranked=sorted(candidates.values(),key=score,reverse=True)
    ranked=[e for e in ranked if len(wanted & set(words(e['text'])))>=min(len(wanted),2)
            or (len(words(e['text']))<=4 and bool(wanted & set(words(e['text']))))
            or bool(set(rare[:1]) & set(words(e['text'])))
            or any(x.lower() in e['text'].lower() for x in expansions)]
    # A requested entity's complete name anchors its attributes. A common
    # role or chain name must not fill the remaining slots with other records.
    entity=re.search(r'\b(?:of|at|for|in)\s+(.+?)[?.!]*$',question,re.I)
    if not entity:
        entity=re.match(r'\s*who\s+(?:manages|leads|runs|owns|heads|directs)\s+(.+?)[?.!]*$',question,re.I)
    entity_words=set(normalize(entity[1],terms)[0].split()) if entity else set()
    entity_matches=[e for e in ranked if len(entity_words)>=2 and entity_words<=set(words(e['text']))]
    primary=(entity_matches or ranked)[:4];context=[];definitions=[]
    if len(subjects)>1:
        diverse=[]
        for name in subjects:
            matches=[e for e in ranked if re.search(r'\b'+re.escape(name)+r's?\b',e['text'],re.I)]
            if matches:
                best=max(matches,key=lambda e:relevance(e,name.lower(),list(terms['aliases'].get(name.lower(),{})),True))
                if best not in diverse:diverse.append(best)
        primary=(diverse+[e for e in primary if e not in diverse])[:6]
    for eid in terms['aliases'].get(topic,{}).values():
        try:definitions.append(store.read(eid))
        except ValueError:pass
    # Fetch bounded neighboring page/unit records directly, without re-searching.
    record_ids={}
    for position,e in enumerate(primary[:3]):
        record=store.record_context(e['id']) if hasattr(store,'record_context') else []
        if record:
            for member in record:record_ids[member['id']]=record[0]['id']
            # Rank requested attributes within their own record before bounded
            # context assembly, retaining exact IDs and source quotations.
            context.extend(sorted(record,key=score,reverse=True))
        else:
            if hasattr(store,'context'):context.extend(store.context(e['id']))
            if position<2 and hasattr(store,'neighbors'):context.extend(store.neighbors(e['id'],radius=2,limit=8))
    combined=[];seen=set();size=0
    for e in primary+definitions[:2]+context:
        if e['id'] in seen or (not readable(e) and e not in definitions):continue
        try:e=window(store.read(e['id']),question)
        except ValueError:continue
        if e['id'] in record_ids:e={**e,'record_id':record_ids[e['id']]}
        if e['collection_id']!=cid:continue
        if size+len(e['text'])>18000 or len(combined)>=12:continue
        combined.append(e);seen.add(e['id']);size+=len(e['text'])
    return {**empty,'evidence':combined,'searches':searches,'characters':size}
