"""Source-backed reporting joins. Page position associates labels, never edges."""
import re
from difflib import SequenceMatcher
from app.answer_retrieval import words
from app.grounded_qa import _location

PERSON=re.compile(r'\b(?:Dr|Mr|Ms|Mrs|Prof)\.\s+[A-Z][\w\'-]*(?:\s+(?:[A-Z]\.|[A-Z][\w\'-]*)){0,5}')
RULE=re.compile(r'\b([A-Za-z][A-Za-z &/-]{0,60}?)\s+reports?\s+to\s+(?:the\s+)?([^\.\n]+)',re.I)
QUESTION=re.compile(r'\b(?:under|reports?\s+to|reporting\s+to|subordinates\s+of|direct\s+reports\s+(?:of|for))\s+(.+?)[?!]*$',re.I)


def terms(text):
    return {('department' if word=='dept' else word.rstrip('s')) for word in words(text)
            if word not in {'the','a','an','of','for','to','all','our','dr','doctor','mr','ms','mrs','prof'}}


def name_matches(request,name):
    wanted=terms(request);known=terms(name)
    if len(wanted)>=2 and wanted<=known:return True
    def tokens(text):return [w for w in words(text) if w not in {'dr','doctor','mr','ms','mrs','prof'}]
    q,n=tokens(request),tokens(name)
    return bool(len(q)==2 and len(n)>=3 and q[-1]==n[-1] and q[0].startswith(n[0])
                and SequenceMatcher(None,''.join(q),''.join(n)).ratio()>=.92)


def nodes(blocks):
    result=[]
    for block in blocks:
        person=PERSON.search(block['text'])
        if not person:continue
        role=block['text'][:person.start()].strip();support=[block]
        if not role:
            box=block['locator'].get('bbox');options=[]
            if box:
                for label in blocks:
                    other=label['locator'].get('bbox')
                    if not other or PERSON.search(label['text']) or RULE.search(label['text']):continue
                    if not 2<=len(label['text'].split())<=20:continue
                    if re.match(r'\s*(?:Ph\.|M\.|B\.|\()',label['text']):continue
                    overlap=min(box[2],other[2])-max(box[0],other[0])
                    width=min(box[2]-box[0],other[2]-other[0]);gap=box[1]-other[3]
                    if width>0 and overlap/width>=.6 and -4<=gap<=24:
                        options.append((abs(gap),label))
            if options:
                options.sort(key=lambda item:item[0])
                if len(options)>1 and abs(options[0][0]-options[1][0])<1:continue
                label=options[0][1];role=label['text'].strip();support.insert(0,label)
        if role and len(role)<180 and not RULE.search(role):
            result.append({'name':person[0].strip(),'role':role,'support':support})
    return result


def failure():
    return {'status':'insufficient_evidence','answer':'I found the role, but the indexed text does not establish its direct reporting relationships. Chart connectors need structural verification.',
            'citations':[],'claims':[],'warnings':[],'coverage':{},'method':'explicit_reporting_relation','answer_style':'limitation'}


def lookup(question,store,evidence):
    request=QUESTION.search(question)
    if not request:return None
    wanted=terms(request[1]);seen=set();found=[]
    if len(wanted)<2:return None
    for seed in evidence:
        if not (wanted<=terms(seed['text']) or any(name_matches(request[1],person[0]) for person in PERSON.finditer(seed['text']))):continue
        key=(seed['collection_id'],seed.get('file_id'),seed.get('unit'))
        if key in seen:continue
        seen.add(key)
        for graph_source in store.graph_context(seed['id']) if hasattr(store,'graph_context') else []:
            graph=graph_source['data']['graph']
            by_id={node['id']:node for node in graph['nodes']}
            for parent in graph['nodes']:
                if not (name_matches(request[1],parent['name']) or wanted<=terms(parent['role'])):continue
                incomplete=graph.get('incomplete_parents',[])
                if not graph.get('complete') and ('*' in incomplete or parent['id'] in incomplete):continue
                edges=[edge for edge in graph['edges'] if edge['parent']==parent['id']]
                if edges:
                    found.append(({**parent,'support':[]},[{**by_id[edge['child']],'support':[]} for edge in edges],
                                  [{**graph_source,'quote_override':edge['text']} for edge in edges]))
        if found:continue
        try:blocks=store.page_context(seed['id'])
        except ValueError:return failure()
        people=nodes(blocks)
        parents=[n for n in people if name_matches(request[1],n['name']) or wanted<=terms(n['role'])]
        for parent in parents:
            rules=[(match,block) for block in blocks for match in RULE.finditer(block['text'])
                   if terms(match[2])==terms(parent['role'])]
            children=[];proof=[]
            for rule,block in rules:
                category=terms(rule[1])
                matching=[n for n in people if category and category<=terms(n['role']) and n!=parent]
                if matching:children.extend(matching);proof.append(block)
            if children:found.append((parent,children,proof))
        if parents and not found:return failure()
    if not found:return None
    # Routed collections may contain the same pinned PDF. Identical source
    # pages and identical relationships are one answer, not an ambiguity.
    unique={}
    for parent,children,proof in found:
        block=(parent['support'] or proof)[0];loc=block['locator']
        source=loc.get('source_sha256') or (block['collection_id'],block.get('file_id'))
        key=(source,loc.get('page'),parent['name'],parent['role'],
             tuple(sorted((child['name'],child['role']) for child in children)))
        unique[key]=(parent,children,proof)
    found=list(unique.values())
    if len(found)!=1:return {'status':'needs_clarification','answer':'More than one source role matches. Which person or organization do you mean?',
                            'citations':[],'claims':[],'warnings':[],'coverage':{},'method':'explicit_reporting_relation','answer_style':'limitation'}
    parent,children,proof=found[0]
    children=list({n['name']+'|'+n['role']:n for n in children}.values())
    answer='Direct reports to '+parent['name']+' are: '+'; '.join(n['name']+' — '+n['role'] for n in children)+'.'
    sources=parent['support']+proof+[block for child in children for block in child['support']]
    citations=[]
    for block in {(block['id'],block.get('quote_override')):block for block in sources}.values():
        spans=list(re.finditer(r'\S+',block['text']))
        quote=block.get('quote_override') or block['text'][:spans[min(25,len(spans))-1].end()]
        citations.append({'evidence_id':block['id'],'quote':quote,'collection_id':block['collection_id'],
                          'generation':block['generation'],'locator':block['locator'],'source_label':_location(block['locator'])})
    labels='; '.join(dict.fromkeys(c['source_label'] for c in citations))
    spoken_labels='; '.join(dict.fromkeys(str(c['locator'].get('source_path','source')).rsplit('/',1)[-1]+', page '+str(c['locator'].get('page','')) for c in citations))
    return {'status':'supported','answer':answer+' Sources: '+labels+'.','speech':answer+' Sources: '+spoken_labels+'.',
            'subject':parent['name'],'claims':[{'text':answer,'supports':[{'evidence_id':c['evidence_id'],'quote':c['quote']} for c in citations]}],
            'citations':citations,'warnings':[],'coverage':{},'method':'explicit_reporting_relation','answer_style':'explanation',
            'verification':'native_vector_graph' if any(block['kind']=='org_chart' for block in proof) else 'explicit_rule_and_current_node_labels',
            'relationship_proof':{'direction':'direct_reports','count':len(children)}}
