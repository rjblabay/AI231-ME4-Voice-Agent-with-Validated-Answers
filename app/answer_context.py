"""Resolve conversational subjects from previously verified answers, not model memory."""
import re

REFERENCE=re.compile(r'\b(?:he|she|him|his|her|their|they|its|it)\b',re.I)
NAME=r'(?:(?:Dr|Mr|Ms|Mrs)\.\s+)?[A-Z][\w\'-]*(?:\s+(?:[A-Z]\.|[A-Z][\w\'-]*)){0,4}'


def clean(name):
    return re.sub(r"[’']s$",'',name.strip(' .'))


def subject(question,claims):
    text=' '.join(c['text'] for c in claims)
    named=re.search(r'\b(?:is also known as|also known as|is named|is|are)\s+('+NAME+r')',text)
    if named:return clean(named[1])
    first=re.match('('+NAME+')',text)
    if first and first[1] not in {'The','This','A','An','I'}:return clean(first[1])
    return ''


def resolve(question,previous):
    """Return a retrieval query; callers must revalidate prior citations first."""
    workplace=bool(re.search(r'\b(?:what|which)\s+(?:company|organization|employer|newspaper)\s+(?:is|was)\s+(?:that|it)\b|\b(?:that|this)\s+(?:company|organization|employer|newspaper)\b',question,re.I))
    reference=bool(REFERENCE.search(question)) or workplace
    if REFERENCE.search(question):
        prefix=question[:REFERENCE.search(question).start()]
        # An explicit subject introduced in this utterance owns its references.
        # Leave clause-level interpretation to retrieval/planning, not history.
        explicit=re.search(r'\b(?:manages|runs|leads|represents|named|called|about|for|of)\s+([\w-]+(?:\s+[\w-]+){1,8})',prefix,re.I)
        if explicit and not re.fullmatch(r'(?:the |a )?(?:job|role|name|age|qualifications|salary|location)(?: of)?',explicit[1].strip(),re.I):
            return {'query':question,'reference':False,'reuse':False}
    if not previous or previous.get('status')!='supported':
        return {'query':question,'reference':reference,'reuse':False}
    person=clean(previous.get('subject') or subject(previous.get('question',''),previous.get('claims',[])))
    prior=previous.get('question','')
    requested=re.match(r'(?:who|what)\s+is\s+(.+?)[?.!]*$',prior,re.I)
    topic=requested[1].strip(' .?!') if requested else ''
    related=bool(topic and topic.casefold() in question.casefold()) or bool(person and person.casefold() in question.casefold())
    if workplace and person:
        context=' '.join(c['text'] for c in previous.get('claims',[]))[:1200]
        return {'query':'Which company or newspaper does '+person+' work for? Previous supported context: '+context,
                'reference':True,'reuse':True}
    if reference and person:
        def replace(match):
            word=match[0].lower()
            tail=question[match.end():]
            possessive=word in {'his','its','their'} or (word=='her' and bool(re.match(r'\s+\w',tail)))
            return person+("'s" if possessive else '')
        return {'query':REFERENCE.sub(replace,question),'reference':True,'reuse':True}
    if related and person and person.casefold() not in question.casefold():
        return {'query':question+' Related subject: '+person+'.','reference':False,'reuse':True}
    return {'query':question,'reference':reference,'reuse':related}
