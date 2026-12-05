"""Source-backed dependency closure and ordering; never infer edges from proximity."""
import re
CODE=re.compile(r'\b([A-Za-z]{1,8})\s*[- ]?\s*(\d{2,6})\b')


def codes(text):return [m[1].upper()+' '+m[2] for m in CODE.finditer(str(text))]


def traverse(rows,target,key,dependencies):
    targets=codes(target)
    if len(targets)!=1:raise ValueError('Specify one dependency target identifier')
    target=targets[0];graph={};conditions={};proof={}
    for index,row in enumerate(rows):
        identifiers=codes(row.get(key,''))
        if len(identifiers)!=1:continue
        name=identifiers[0];raw=str(row.get(dependencies,'')).strip();parents=codes(raw)
        condition=[]
        if re.search(r'\bor\b',raw,re.I):condition=['Alternative prerequisites require a choice: '+raw];parents=[]
        elif not parents and raw.casefold() not in {'none','no','n/a','nil','-'}:
            condition=[raw or 'Prerequisite entry is blank or unavailable']
        value=(tuple(sorted(set(parents))),tuple(condition))
        if name in graph and (graph[name],tuple(conditions[name]))!=value:raise ValueError('Conflicting prerequisite records: '+name)
        graph[name]=value[0];conditions[name]=condition;proof.setdefault(name,[]).append(index)
    active=set();visited=set();order=[];missing=[];constraints={}
    def visit(name,depth=0):
        if depth>64 or len(visited)>1000:raise ValueError('Dependency traversal budget exceeded')
        if name in active:raise ValueError('Cyclic prerequisite graph')
        if name in visited:return
        if name not in graph:missing.append(name);visited.add(name);return
        active.add(name)
        for parent in graph[name]:visit(parent,depth+1)
        active.remove(name);visited.add(name);order.append(name)
        if conditions[name]:constraints[name]=conditions[name]
    visit(target)
    levels={}
    for name in order:levels[name]=max((levels.get(p,-1)+1 for p in graph[name]),default=0)
    layers=[[name for name in order if levels[name]==level] for level in sorted(set(levels.values()))]
    ancestors={}
    for name in order:
        ancestors[name]=set(graph[name])
        for parent in graph[name]:ancestors[name].update(ancestors.get(parent,set()))
    prerequisites=[n for n in order if n!=target]
    concurrent_pairs=[[a,b] for i,a in enumerate(prerequisites) for b in prerequisites[i+1:]
                      if a not in ancestors[b] and b not in ancestors[a]]
    return {'target':target,'order':order,'layers':[sorted(layer) for layer in layers],
            'concurrent_pairs':concurrent_pairs,
            'edges':[{'prerequisite':p,'course':n,'source_rows':proof[n]} for n in order for p in graph[n]],
            'constraints':constraints,'missing_nodes':sorted(set(missing)), 'partial':bool(missing or constraints),
            'interpretation':'Layers are independent in the prerequisite graph; semester scheduling and non-course constraints still apply.'}


def voice_target(question):
    """Recognize a single course dependency question; leave compound analysis to the planner."""
    if not re.search(r'\b(?:pre[- ]?requisites?|prereqs?)\b', question, re.I):
        return None
    if re.search(r'\b(?:units|concurrent|parallel|layers|compare|schedule|which courses require)\b', question, re.I):
        return None
    match = re.fullmatch(r"(?:please )?(?:(?:trace|list|show|find|give me|what (?:is|are)) (?:me )?(?:all )?(?:the )?(?:pre[- ]?requisites?|prereqs?)(?: chain)? (?:of|for)|what (?:are|is)) ([a-z]{1,8}[ -]?\d{2,6})(?:['’]s (?:pre[- ]?requisites?|prereqs?))?[?.!]*", question.strip(), re.I)
    return codes(match[1])[0] if match else None


def voice_trace(store, session_id, target):
    from app.grounded_qa import _location
    try:
        preferred = store.resolve(session_id=session_id)
    except ValueError:
        preferred = ''
    with store.db() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='answer_scope'").fetchone()
        scope = db.execute('SELECT mode FROM answer_scope WHERE session_id=?',(session_id,)).fetchone() if exists else None
    collections = [preferred] if scope and scope[0]=='collection' else store.route(target, preferred, 3)
    rows, sources = [], {}
    for cid in collections:
        for record in store.records(cid, kinds=['table']):
            table = record['data'].get('rows', [])
            for index, row in enumerate(table[:5]):
                headers = [re.sub(r'[^a-z]', '', str(cell).lower()) for cell in row]
                if 'coursecode' not in headers or 'prerequisites' not in headers and 'prerequisite' not in headers:
                    continue
                current = store.read(record['id'])
                key = headers.index('coursecode')
                dep = next(i for i,h in enumerate(headers) if h in ('prerequisites','prerequisite'))
                for entry in current['data']['rows'][index+1:]:
                    if len(entry)<=max(key,dep):continue
                    code = codes(entry[key])
                    if len(code)!=1:continue
                    rows.append({'code':code[0], 'deps':entry[dep] or ''})
                    sources.setdefault(code[0], _location(current['locator']))
                break
    if target not in sources:
        return f'I could not verify the prerequisite row for {target} in the available curriculum tables.'
    result = traverse(rows, target, 'code', 'deps')
    statements = []
    for course in reversed(result['order']):
        parents = [edge['prerequisite'] for edge in result['edges'] if edge['course']==course]
        if parents:statements.append(course+' requires '+', '.join(parents)+'.')
        elif course in result['constraints']:statements.append(course+': '+'; '.join(result['constraints'][course])+'.')
        else:statements.append(course+' has no listed prerequisites.')
    if result['missing_nodes']:statements.append('Missing course records: '+', '.join(result['missing_nodes'])+'.')
    return ' '.join(statements)+' Sources: '+'; '.join(dict.fromkeys(sources[c] for c in result['order']))+'.'
