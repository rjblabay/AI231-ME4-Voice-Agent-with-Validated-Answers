"""Source constraints derived from actual imported filenames and user wording."""
from dataclasses import dataclass,asdict
from difflib import SequenceMatcher
from pathlib import Path
import re

COMMON=set('inventory store suppliers supplier stock data workbook no circular refs ref table tables v1 v2 v3'.split())
NUMBER_WORDS=dict(zip('one two three four five six seven eight nine ten eleven twelve'.split(),map(str,range(1,13))))


def words(text):
    text=re.sub(r"['’]s\b",'',text.casefold())
    return [NUMBER_WORDS.get(w,w[:-1] if len(w)>3 and w.endswith('s') and not w.endswith('ss') else w)
            for w in re.findall(r'[a-z0-9]+',text)]


@dataclass(frozen=True)
class AnalysisRequest:
    question:str
    collection_id:str
    file_ids:tuple
    source_entities:tuple
    source_revision:str
    inherited:bool=False
    version:int=1

    def to_dict(self):return asdict(self)


def bind_request(question,status,hint=None):
    entities={};office=set()
    for file in status['files']:
        if file['kind']!='xlsx':continue
        office.add(file['file_id'])
        alias=' '.join(w for w in words(Path(file['path']).stem) if w not in COMMON)
        if alias:entities.setdefault(alias,[]).append(file['file_id'])
    normalized=' '+' '.join(words(question))+' '
    named=[alias for alias in entities if ' '+alias+' ' in normalized]
    named.sort(key=lambda alias:normalized.index(' '+alias+' '))
    inherited=False
    if not named and hint and hint.get('source_entities'):
        named=[e for e in hint['source_entities'] if e in entities];inherited=bool(named)
    if not named:
        query_words=words(question);near=[]
        for alias in entities:
            parts=alias.split()
            if len(parts)<2:continue
            if any(SequenceMatcher(None,part,word).ratio()>=.85 for part in parts if len(part)>=4 for word in query_words):near.append(alias)
        if near:raise ValueError('The store name was unclear. Please specify '+ ' or '.join(near)+'.')
        structured=bool(re.search(r'\b(?:products?|suppliers?|inventory|stock|prices?|shortages?|beverages|barcodes?|SKUs?)\b',question,re.I))
        if len(entities)>1 and structured and not re.search(r'\b(?:both|each store|all stores|between|two inventories)\b',question,re.I):
            raise ValueError('Which store should I use: '+' or '.join(entities)+'?')
    selected={fid for alias in named for fid in entities[alias]}
    allowed=tuple(f['file_id'] for f in status['files'] if not named or f['file_id'] not in office or f['file_id'] in selected)
    return AnalysisRequest(question,status.get('collection_id') or status.get('id',''),allowed,tuple(named),status['source_revision'],inherited)


def check_filters(question,query):
    requested=set(words(question));ignored={'item','status','total','qty','quantity','column','value','id','number'}
    for item in query.get('filters',[]):
        field=set(words(item.get('column','')))-ignored
        value=set(words(str(item.get('value',''))))
        if not ((field|value)&requested):
            raise ValueError('Filter not requested: '+str(item.get('column'))+'. Preserve the question scope.')


def check_explicit_arithmetic(question,query):
    """An explicitly requested arithmetic operation needs an executed expression."""
    required=[]
    for pattern,op in [(r'\b(?:multiplied by|multiply)\b|×|\b(?:quantity|qty|price|cost|value|stock|\d+(?:\.\d+)?)\s+times\b','mul'),
                       (r'\b(?:divided by|divide)\b|÷','div'),
                       (r'\bplus\b','add')]:
        if re.search(pattern,question,re.I):required.append(op)
    def operators(node):
        if isinstance(node,dict):
            yield node.get('op')
            for value in node.values():yield from operators(value)
        elif isinstance(node,list):
            for value in node:yield from operators(value)
    present=set(operators(query.get('derive',[])))
    for op in required:
        if op not in present:raise ValueError('Recompute the requested '+op+' operation from source rows using a derived expression; a precomputed summary does not execute the requested calculation.')
