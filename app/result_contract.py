"""Canonical source-preserving view of executed results, shared by all readers."""
from decimal import Decimal,localcontext,ROUND_HALF_UP
import json,re
from app.table_calculations import _number


def value_text(value):
    try:
        text=format(_number(value),',f')
        return text.rstrip('0').rstrip('.') if '.' in text else text
    except ValueError:return str(value) if value is not None else 'unavailable'


def row_text(row):
    def field_value(key,value):
        if re.search(r'barcode|\bsku\b|\bcode\b|\bid\b',key,re.I):return str(value)
        if re.search(r'\b(?:price|cost|revenue|profit)\b|(?:stock|inventory) value|value.*\bPHP\b',key,re.I):
            try:return format(_number(value).quantize(Decimal('.01'),rounding=ROUND_HALF_UP),',.2f')
            except (ValueError,ArithmeticError):pass
        return value_text(value)
    keys=list(row)
    if len(keys)==2 and (keys[0].casefold() in {'field','attribute','property','key'} or len(keys[1])>40):
        return value_text(row[keys[0]])+': '+value_text(row[keys[1]])+'.'
    return ', '.join(str(key)+': '+field_value(str(key),value) for key,value in row.items())+'.'


def result_view(result):
    """Adapt old artifacts without trusting their speech or generating new facts."""
    units=[];sources=[];operations=[];summaries=[];seen=set()
    def add(text,kind,**metadata):
        fingerprint=re.sub(r'\s+',' ',text).strip().casefold()
        if fingerprint and fingerprint not in seen:
            seen.add(fingerprint);units.append({'kind':kind,'text':text,**metadata})
    for output in result.get('outputs',[]):
        data=output.get('result',{})
        if data.get('status') not in (None,'supported'):continue
        kind=output.get('action');plan=output.get('plan',{});query=plan.get('query',{})
        operations.append({'action':kind,'plan':plan,'input_rows':data.get('input_rows'),
                           'matched_rows':data.get('matched_rows'),'total_output_rows':data.get('total_output_rows'),
                           'output_rows':len(data.get('rows',[])),'truncated':data.get('truncated',False)})
        if kind=='lookup':
            facts=[c['text'] for c in data.get('claims',[]) if isinstance(c.get('text'),str)]
            if not facts:
                text=data.get('answer') or data.get('speech','')
                facts=[re.split(r'\s+Sources?:\s*',text,maxsplit=1)[0]]
            for fact in facts:add(fact,'fact')
            sources.extend(c['source_label'] for c in data.get('citations',[]) if c.get('source_label'))
        elif kind=='table':
            rows=data.get('all_rows',data.get('rows',[]))
            if not rows:
                joins=query.get('joins',[])
                text=('No matching '+str(joins[0].get('left_on','join key'))+' values were found between the tables.'
                      if joins and not query.get('filters') else 'No rows matched the requested conditions.')
                add(text,'empty')
            for row in rows:
                add(row_text(row),'row',row=row,ranked=bool(query.get('order_by')),table_id=query.get('source'))
            if query.get('group_by') and len(rows)>5:
                totals=[]
                if (not data.get('truncated') or 'all_rows' in data) and not data.get('all_rows_truncated') and len(rows)==data.get('total_output_rows',len(rows)):
                    with localcontext() as ctx:
                        ctx.prec=100
                        for agg in query.get('aggregates',[]):
                            if agg.get('op') not in ('sum','count'):continue
                            label=agg.get('as')
                            try:total=sum((_number(r[label]) for r in rows),Decimal(0))
                            except (KeyError,ValueError):continue
                            totals.append(row_text({str(label):total}).rstrip('.'))
                summaries.append('The breakdown contains '+str(len(rows))+' groups.'+
                                 (' Across those groups, '+', '.join(totals)+'.' if totals else ''))
                if query.get('order_by') and query.get('limit',200)<=5:
                    summaries.append('Top '+str(min(query['limit'],len(rows)))+' results: '+' '.join(row_text(row) for row in rows[:query['limit']]))
        elif kind=='graph':
            add('Prerequisite completion order: '+', then '.join(data.get('order',[]))+'.','graph')
            pairs=data.get('concurrent_pairs',[])
            add(('Courses that can run concurrently by prerequisites: '+ '; '.join(' and '.join(p) for p in pairs)+'.')
                if pairs else 'No independent prerequisite pairs were identified.','graph')
            if data.get('constraints'):add('Other conditions: '+json.dumps(data['constraints'])+'.','graph')
            if data.get('missing_nodes'):add('Missing prerequisite records: '+', '.join(data['missing_nodes'])+'.','graph')
            add(data.get('interpretation','Semester availability still needs to be checked.'),'graph')
        elif kind=='python':
            add('Python calculation: '+json.dumps(data.get('result'),ensure_ascii=False)+'.','calculation')
            if data.get('validation_note'):add(data['validation_note'],'limitation')
    sources.extend(v['source'] for v in result.get('inputs',{}).values() if v.get('source'))
    missing=list(dict.fromkeys(str(m) for m in result.get('missing',[]) if m))
    for part in missing:add('Unanswered: '+part.rstrip('.')+'.','limitation')
    if not units and result.get('answer'):add(result['answer'],'fact')
    return {'version':1,'question':result.get('question',''),'source_revision':result.get('source_revision'),
            'validation_state':'partial' if missing or result.get('partial') else result.get('status','supported'),
            'units':units,'sources':list(dict.fromkeys(sources)),'operations':operations,'missing':missing,
            'summaries':list(dict.fromkeys(summaries))}


def source_text(view):
    sources=view['sources']
    return (('Source: ' if len(sources)==1 else 'Sources include ')+sources[0]+'.') if sources else ''


def page(view,start=0,size=3):
    end=min(start+size,len(view['units']))
    text='\n'.join(unit['text'] for unit in view['units'][start:end]) or 'The saved result has no further details.'
    if end<len(view['units']):text+='\nSay more for the next page.'
    elif view['sources']:text+='\n'+source_text(view)
    return {'speech':text,'start':start,'end':end,'total':len(view['units'])}


def notification_text(result):
    if not isinstance(result.get('outputs'),list):return result.get('speech') or result.get('answer') or 'The saved result is available.'
    view=result_view(result);units=view['units']
    if view['summaries']:
        text=' '.join([u['text'] for u in units if u['kind']!='row']+view['summaries'])
    else:
        chosen=units if len(units)<=10 else units[:3]
        text='\n'.join(u['text'] for u in chosen)
        if len(chosen)<len(units):text+='\nThere are more result details.'
    if view['missing'] and 'Unanswered:' not in text:
        text+='\n'+' '.join('Unanswered: '+m.rstrip('.')+'.' for m in view['missing'])
    if not text:text='The result is saved.'
    if view['sources']:text+='\n'+source_text(view)
    return text+"\nSay 'read the full breakdown' to hear the saved result."


def speech_chunks(text,limit=900):
    """Transport chunks preserve all words and do not split on abbreviations."""
    pending=''
    for token in re.findall(r'\S+\s*',text):
        while len(token)>limit:
            if pending:yield pending.rstrip();pending=''
            yield token[:limit];token=token[limit:]
        if len(pending)+len(token)>limit:
            yield pending.rstrip();pending=''
        pending+=token
    if pending.strip():yield pending.rstrip()
