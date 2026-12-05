"""Bind imported entities/identifiers before considering public-web fallback."""
import re
from app.answer_retrieval import catalog,words,STOP


def local_binding(store,collection_id,question):
    if not collection_id:return None
    terms=catalog(store,collection_id,store.status(collection_id))
    tokens=set(words(question))-STOP
    if tokens & set(terms['aliases']):return 'source-defined acronym'
    for prefix,number in re.findall(r'\b([A-Za-z]{1,6})\s*(\d{2,5})\b',question):
        if prefix.lower() in terms['vocabulary'] and number in terms['vocabulary']:
            return 'source-defined identifier'
    rare=[w for w in tokens if len(w)>=4 and w in terms['vocabulary']
          and terms['frequencies'].get(w,0)<=max(3,terms['records']//50)]
    named=re.findall(r'\b[A-Z][\w-]+(?:\s+[A-Z][\w-]+)+',question)
    if len(rare)>=2 and any(len(set(words(name)) & set(rare))>=2 for name in named):
        return 'source-specific named entity'
    return None
