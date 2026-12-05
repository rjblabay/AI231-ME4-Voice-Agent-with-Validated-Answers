"""Typed, bounded table operations. Plans are data, never SQL or Python."""
from collections import defaultdict
from decimal import Decimal,localcontext,ROUND_HALF_UP
import re
from app.table_calculations import _number

MAX_ROWS=100000
ALIASES={'quantity':'qty','quantities':'qty','average':'avg','prerequisites':'prerequisite','requisites':'requisite'}


def canonical(value):
    words=re.findall(r'\w+',str(value).casefold())
    return ''.join(ALIASES.get(w,w) for w in words)


def column(name,columns):
    if not isinstance(name,str):raise ValueError('Column names must be strings')
    exact=[c for c in columns if c==name]
    matches=exact or [c for c in columns if canonical(c)==canonical(name)]
    if len(matches)!=1:raise ValueError('Missing or ambiguous column: '+name)
    return matches[0]


def expression(node,row,depth=0):
    if depth>16 or not isinstance(node,dict):raise ValueError('Invalid arithmetic expression')
    if set(node)=={'compare','labels'}:
        a,b=[expression(x,row,depth+1) for x in node['compare']]
        return node['labels'][0 if a<b else 1 if a==b else 2]
    if set(node)=={'col'}:return _number(row[column(node['col'],row)])
    if set(node)=={'value'}:return _number(node['value'])
    if set(node)!={'op','args'} or not isinstance(node['args'],list) or not 1<=len(node['args'])<=8:
        raise ValueError('Invalid arithmetic operator')
    args=[expression(x,row,depth+1) for x in node['args']];op=node['op']
    if op=='add':return sum(args,Decimal(0))
    if op=='mul':
        value=Decimal(1)
        for x in args:value*=x
        return value
    if op=='sub' and len(args)==2:return args[0]-args[1]
    if op=='div' and len(args)==2:
        if not args[1]:raise ValueError('Division by zero')
        return args[0]/args[1]
    if op=='abs' and len(args)==1:return abs(args[0])
    if op=='min':return min(args)
    if op=='max':return max(args)
    if op=='round' and len(args)==2:
        if args[1]!=int(args[1]) or abs(args[1])>12:raise ValueError('Invalid decimal places')
        return args[0].quantize(Decimal(1).scaleb(-int(args[1])),rounding=ROUND_HALF_UP)
    raise ValueError('Unsupported arithmetic operator')


def records(table):
    headers=table.get('columns');raw=table.get('rows')
    if not isinstance(headers,list) or not headers or any(not isinstance(c,str) or not c.strip() or c.startswith('__') for c in headers):
        raise ValueError('Missing explicit unique headers')
    if len(set(headers))!=len(headers):raise ValueError('Duplicate column headers')
    if not isinstance(raw,list) or len(raw)>MAX_ROWS:raise ValueError('Table row budget exceeded')
    out=[]
    for row in raw:
        if not isinstance(row,list) or len(row)!=len(headers):raise ValueError('Ragged table row')
        if any(not isinstance(v,(str,int,float,Decimal,type(None))) or isinstance(v,bool) for v in row):
            raise ValueError('Unsupported cell type')
        out.append(dict(zip(headers,row)))
    return out


def filtered(row,item):
    if not isinstance(item,dict) or set(item)!={'column','op','value'}:raise ValueError('Invalid filter')
    value=row[column(item['column'],row)];expected=item['value'];op=item['op']
    if op in ('eq','ne'):
        equal=(str(value).casefold()==str(expected).casefold()) if isinstance(expected,str) else _number(value)==_number(expected)
        return equal if op=='eq' else not equal
    left,right=_number(value),_number(expected)
    if op=='gt':return left>right
    if op=='gte':return left>=right
    if op=='lt':return left<right
    if op=='lte':return left<=right
    raise ValueError('Unsupported filter operator')


def execute(plan,tables):
    """Execute filters/derivations/joins/aggregation/ranking over complete snapshots."""
    allowed={'source','joins','derive','filters','group_by','aggregates','order_by','limit','columns'}
    if not isinstance(plan,dict) or set(plan)-allowed or plan.get('source') not in tables:
        raise ValueError('Unknown query plan field or source')
    for name in ('joins','derive','filters','group_by','aggregates','order_by','columns'):
        value=plan.get(name,[])
        if not isinstance(value,list) or len(value)>30:raise ValueError('Invalid or oversized query step')
    if len(plan.get('joins',[]))>3:raise ValueError('Join budget exceeded')
    # Validate operation types before row execution, including empty inputs.
    for item in plan.get('filters',[]):
        if not isinstance(item,dict) or set(item)!={'column','op','value'} or item['op'] not in {'eq','ne','gt','gte','lt','lte'}:raise ValueError('Invalid filter')
    for item in plan.get('aggregates',[]):
        if not isinstance(item,dict) or set(item)-{'op','column','as'} or item.get('op') not in {'count','sum','mean','average','min','max'}:raise ValueError('Invalid aggregate')
    for item in plan.get('derive',[]):
        def validate_expr(node,depth=0):
            if depth>16 or not isinstance(node,dict):raise ValueError('Invalid arithmetic expression')
            if set(node)=={'compare','labels'}:
                if not isinstance(node['compare'],list) or len(node['compare'])!=2 or not isinstance(node['labels'],list) or len(node['labels'])!=3 or any(not isinstance(v,str) or len(v)>100 for v in node['labels']):raise ValueError('Invalid comparison labels')
                for arg in node['compare']:validate_expr(arg,depth+1)
                return
            if set(node)=={'col'}:
                if not isinstance(node['col'],str):raise ValueError('Invalid column reference')
                return
            if set(node)=={'value'}:_number(node['value']);return
            if set(node)!={'op','args'} or node['op'] not in {'add','sub','mul','div','abs','min','max','round'} or not isinstance(node['args'],list) or not 1<=len(node['args'])<=8:raise ValueError('Invalid arithmetic operator')
            for arg in node['args']:validate_expr(arg,depth+1)
        if not isinstance(item,dict) or 'expr' not in item:raise ValueError('Invalid derived column')
        validate_expr(item['expr'])
    rows=records(tables[plan['source']]);input_rows={plan['source']:len(rows)};join_reports=[]
    # Derivations run before joins and can also refer to qualified right columns
    # via the same list; expressions are deferred until their dependencies exist.
    pending=list(plan.get('derive',[]))
    for item in pending:
        if not isinstance(item,dict) or set(item)!={'name','expr'} or not isinstance(item['name'],str) or item['name'].startswith('__'):
            raise ValueError('Invalid derived column')
    with localcontext() as ctx:
        ctx.prec=100
        def derive_available(final=False):
            for item in pending[:]:
                if rows and item['name'] in rows[0]:raise ValueError('Derived column would overwrite a source column')
                try:values=[expression(item['expr'],r) for r in rows]
                except ValueError as exc:
                    if not final and str(exc).startswith('Missing or ambiguous column:'):continue
                    raise
                for row,value in zip(rows,values):row[item['name']]=value
                pending.remove(item)
        derive_available()
        for join in plan.get('joins',[]):
            if not isinstance(join,dict) or set(join)-{'table','left_on','right_on','prefix','how'}:
                raise ValueError('Invalid join fields')
            if join.get('table') not in tables:raise ValueError('Unknown joined table')
            how=join.get('how','inner')
            if how not in ('inner','left'):raise ValueError('Unsupported join type')
            prefix=join.get('prefix','right')
            if not isinstance(prefix,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,30}',prefix):raise ValueError('Invalid join prefix')
            right=records(tables[join['table']]);input_rows[join['table']]=len(right)
            right_columns=tables[join['table']]['columns'];key=column(join['right_on'],right_columns)
            index={}
            for row in right:
                value=row[key]
                if value in ('',None):raise ValueError('Missing join key')
                if value in index:raise ValueError('Ambiguous duplicate join key: '+str(value))
                index[value]=row
            left_columns=list(rows[0]) if rows else tables[plan['source']]['columns']
            left_key=column(join['left_on'],left_columns);joined=[];unmatched=0
            qualified=[prefix+'.'+c for c in right_columns]
            if any(c in left_columns for c in qualified):raise ValueError('Join prefix collides with existing columns')
            for row in rows:
                if row[left_key] in ('',None):raise ValueError('Missing left join key')
                other=index.get(row[left_key])
                if other is None:
                    unmatched+=1
                    if how=='left':joined.append({**row,**dict.fromkeys(qualified)})
                else:joined.append({**row,**{prefix+'.'+c:other[c] for c in right_columns}})
                if len(joined)>MAX_ROWS:raise ValueError('Join row budget exceeded')
            rows=joined;join_reports.append({'table':join['table'],'how':how,'unmatched_left_rows':unmatched})
            derive_available()
        derive_available(final=True)
        for item in plan.get('filters',[]):rows=[r for r in rows if filtered(r,item)]
        matched=len(rows);group_names=plan.get('group_by',[]);aggregates=plan.get('aggregates',[])
        if group_names and not aggregates:raise ValueError('Grouping requires aggregates')
        if aggregates:
            schema=list(rows[0]) if rows else list(tables[plan['source']]['columns'])+[i['name'] for i in plan.get('derive',[])]
            groups=[column(c,schema) for c in group_names];buckets=defaultdict(list)
            for row in rows:buckets[tuple(row[c] for c in groups)].append(row)
            if not groups and not buckets:buckets[()]=[]
            output=[]
            for key,items in buckets.items():
                record=dict(zip(groups,key))
                for agg in aggregates:
                    if not isinstance(agg,dict) or set(agg)-{'op','column','as'}:raise ValueError('Invalid aggregate')
                    label=agg.get('as');op=agg.get('op')
                    if not isinstance(label,str) or not label or label in record:raise ValueError('Duplicate or missing aggregate label')
                    if op=='count':value=len(items)
                    else:
                        name=column(agg.get('column'),schema);values=[_number(r[name]) for r in items]
                        if op=='sum':value=sum(values,Decimal(0))
                        elif not values:raise ValueError('No numeric rows for aggregate')
                        elif op in ('mean','average'):value=sum(values,Decimal(0))/len(values)
                        elif op=='min':value=min(values)
                        elif op=='max':value=max(values)
                        else:raise ValueError('Unsupported aggregate')
                    record[label]=value
                output.append(record)
            rows=output
        for item in reversed(plan.get('order_by',[])):
            if not isinstance(item,dict) or set(item)-{'column','direction','type'} or not {'column','direction'}<=set(item) or item['direction'] not in ('asc','desc') or item.get('type','auto') not in {'auto','number','text'}:
                raise ValueError('Invalid sort')
            if not rows:break
            name=column(item['column'],rows[0])
            try:
                keys=[_number(r[name]) for r in rows]
                rows=[r for _,r in sorted(zip(keys,rows),key=lambda pair:pair[0],reverse=item['direction']=='desc')]
            except ValueError:
                if item.get('type')=='number' or any(r[name] in (None,'') or str(r[name]).startswith('UNAVAILABLE') or str(r[name]).lower() in {'nan','inf','infinity','-inf','-infinity'} for r in rows):raise ValueError('Cannot sort missing numeric values')
                if item.get('type','auto')=='auto':
                    numeric=0
                    for r in rows:
                        try:_number(r[name]);numeric+=1
                        except ValueError:pass
                    if numeric:raise ValueError('Mixed numeric and invalid sort values')
                rows.sort(key=lambda r:str(r[name]),reverse=item['direction']=='desc')
        total_output=len(rows);limit=plan.get('limit',200)
        if type(limit) is not int or not 1<=limit<=1000:raise ValueError('Result row limit must be 1 through 1000')
        rows=rows[:limit]
        if plan.get('columns') and rows:
            names=[column(c,rows[0]) for c in plan['columns']]
            rows=[{c:r[c] for c in names} for r in rows]
        def serial(value):return str(value) if isinstance(value,Decimal) else value
        rows=[{k:serial(v) for k,v in r.items()} for r in rows]
        return {'rows':rows,'input_rows':input_rows,'matched_rows':matched,'output_rows':len(rows),
                'total_output_rows':total_output,'truncated':total_output>limit,'joins':join_reports,
                'partial':any(j['how']=='left' and j['unmatched_left_rows'] for j in join_reports),
                'derived_columns':plan.get('derive',[]),'numeric_policy':'Decimal precision 100; missing numeric inputs rejected'}
