"""Exact attribute reads from one source-defined record; no generated values."""
import re
from app.answer_retrieval import words,STOP
from app.grounded_qa import _location


def stem(word):
    return re.sub(r'(?:ers?|es|s)$','',word) if len(word)>4 else word


def lookup(question,evidence):
    groups={e.get('record_id') for e in evidence if e.get('record_id')}
    if len(groups)!=1:return None
    record_id=next(iter(groups));members=[e for e in evidence if e.get('record_id')==record_id]
    header=next((e for e in members if e['id']==record_id),None)
    if not header:return None
    requested={stem(w) for w in words(question) if w not in STOP}
    fields=[];partial=[]
    for e in members:
        if e['id']==record_id:continue
        for match in re.finditer(r'(?:^|[;·\n])\s*([^:;·\n]{1,48}):\s*([^;·\n]+)',e['text']):
            label,value=match[1].strip(),match[2].strip()
            attributes={stem(w) for w in words(label)}
            if attributes and attributes&requested and value:
                quote=match[0].lstrip(';·\n ')
                if len(quote.split())<=25:
                    entry=(label,value,quote,e)
                    if attributes<=requested:fields.append(entry)
                    else:partial.append((len(attributes&requested),-len(attributes-requested),entry))
    if not fields and partial:
        best=max((item[0],item[1]) for item in partial)
        choices=[item[2] for item in partial if item[:2]==best]
        if len({item[0] for item in choices})==1:fields=choices
    if not fields:return None
    # Duplicated/conflicting attributes require explicit resolution, not a
    # first-row guess. All returned fields share the verified record header.
    by_label={}
    for label,value,quote,e in fields:
        if label in by_label and by_label[label][0]!=value:return None
        by_label[label]=(value,quote,e)
    title=re.sub(r'^\s*(?:\d+\s*[·•.)-]\s+|#{1,6}\s+)','',header['text']).strip()
    text=title+': '+'; '.join(label+': '+item[0] for label,item in by_label.items())+'.'
    supports=[];citations=[]
    header_words=list(re.finditer(r'\S+',header['text']))
    header_quote=header['text'][:header_words[min(25,len(header_words))-1].end()]
    for e,quote in [(header,header_quote)]+[(item[2],item[1]) for item in by_label.values()]:
        # Keep original whitespace in quotes, as required by the source gate.
        if quote not in e['text']:return None
        support={'evidence_id':e['id'],'quote':quote}
        supports.append(support)
        citations.append({**support,'collection_id':e['collection_id'],'generation':e['generation'],
                          'locator':e['locator'],'source_label':_location(e['locator'])})
    sources='; '.join(dict.fromkeys(c['source_label'] for c in citations))
    return {'status':'supported','answer':text+' Sources: '+sources+'.','speech':text+' Sources: '+sources+'.',
            'claims':[{'text':text,'supports':supports}],'citations':citations,'warnings':[],'coverage':{},
            'method':'exact_record_attribute','answer_style':'explanation','verification':'current_record_fields'}
