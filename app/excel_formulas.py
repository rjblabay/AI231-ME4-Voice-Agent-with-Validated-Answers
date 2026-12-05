"""A bounded Excel formula interpreter. No eval, macros, links or external calls."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP,localcontext
import operator
import re


class FormulaError(ValueError):pass


def col_number(text):
    result=0
    for ch in text.upper():result=result*26+ord(ch)-64
    return result


def col_name(number):
    out=''
    while number:number,rem=divmod(number-1,26);out=chr(65+rem)+out
    return out


TOKEN=re.compile(r'''\s*(?:(?P<string>"(?:[^"]|"")*")|(?P<ref>(?:(?:'[^']*(?:''[^']*)*'|[A-Za-z_][A-Za-z0-9_]*)!)?(?:\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?|\$?[A-Z]{1,3}:\$?[A-Z]{1,3}))|(?P<number>\d+(?:\.\d*)?(?:[Ee][+-]?\d+)?)|(?P<word>[A-Za-z_][A-Za-z0-9_.]*)|(?P<op><=|>=|<>|[+*/^&=<>(),%\-]))''')
PRECEDENCE={'=':1,'<>':1,'<':1,'>':1,'<=':1,'>=':1,'&':2,'+':3,'-':3,'*':4,'/':4,'^':5}


def parse(text):
    if not isinstance(text,str) or len(text)>4000:raise FormulaError('formula size limit')
    tokens=[];position=0;text=text.lstrip('=')
    while position<len(text):
        if not text[position:].strip():break
        match=TOKEN.match(text,position)
        if not match:raise FormulaError('unsupported formula syntax')
        tokens.append((match.lastgroup,match[match.lastgroup]));position=match.end()
    if len(tokens)>1000:raise FormulaError('formula token limit')
    cursor=0
    def expression(minimum=0,depth=0):
        nonlocal cursor
        if depth>40 or cursor>=len(tokens):raise FormulaError('invalid formula expression')
        kind,value=tokens[cursor];cursor+=1
        if value in ('+','-'):left=('unary',value,expression(6,depth+1))
        elif value=='(':
            left=expression(0,depth+1)
            if cursor>=len(tokens) or tokens[cursor][1]!=')':raise FormulaError('unbalanced formula')
            cursor+=1
        elif kind=='number':left=('value',Decimal(value))
        elif kind=='string':left=('value',value[1:-1].replace('""','"'))
        elif kind=='ref':left=('ref',value)
        elif kind=='word' and value.upper() in ('TRUE','FALSE'):left=('value',value.upper()=='TRUE')
        elif kind=='word' and cursor<len(tokens) and tokens[cursor][1]=='(':
            cursor+=1;args=[]
            if tokens[cursor][1]!=')':
                while True:
                    args.append(expression(0,depth+1))
                    if cursor>=len(tokens):raise FormulaError('unclosed function')
                    if tokens[cursor][1]!=',':break
                    cursor+=1
            if cursor>=len(tokens) or tokens[cursor][1]!=')':raise FormulaError('unclosed function')
            cursor+=1;left=('call',value.upper(),args)
        else:raise FormulaError('unsupported formula token')
        while cursor<len(tokens):
            op=tokens[cursor][1]
            if op=='%':cursor+=1;left=('binary','/',left,('value',Decimal(100)));continue
            precedence=PRECEDENCE.get(op,-1)
            if precedence<minimum:break
            cursor+=1;right=expression(precedence if op=='^' else precedence+1,depth+1)
            left=('binary',op,left,right)
        return left
    try:tree=expression()
    except (IndexError,InvalidOperation) as exc:raise FormulaError('invalid formula') from exc
    if cursor!=len(tokens):raise FormulaError('trailing formula tokens')
    return tree


def number(value):
    if value is None or value=='':return Decimal(0)
    if isinstance(value,bool):return Decimal(int(value))
    try:out=Decimal(str(value))
    except (InvalidOperation,ValueError):raise FormulaError('non-numeric formula input') from None
    if not out.is_finite():raise FormulaError('nonfinite formula input')
    return out


@dataclass
class Range:
    book:object
    sheet:str
    first_col:int
    last_col:int
    first_row:int
    last_row:int
    whole_column:bool=False

    def grid(self):
        return [[self.book.value(self.sheet,col_name(c)+str(r)) for c in range(self.first_col,self.last_col+1)]
                for r in range(self.first_row,self.last_row+1)]
    def flat(self):return [v for row in self.grid() for v in row]


class Workbook:
    def __init__(self,cells,as_of=None):
        self.cells=cells;self.as_of=as_of or date.today();self.cache={};self.active=set();self.parsed={};self.steps=0
        self.sizes={s:max([int(re.search(r'\d+',r)[0]) for r in data] or [1]) for s,data in cells.items()}
        if sum(map(len,cells.values()))>300000:raise FormulaError('workbook cell limit')

    def value(self,sheet,ref):
        if sheet not in self.cells:raise FormulaError('unknown worksheet')
        key=(sheet,ref.replace('$',''))
        if key in self.cache:return self.cache[key]
        if key in self.active:raise FormulaError('circular formula dependency')
        cell=self.cells[sheet].get(key[1],{})
        if not cell.get('formula'):return cell.get('value')
        self.active.add(key)
        try:
            formula=cell['formula']
            if formula not in self.parsed:self.parsed[formula]=parse(formula)
            with localcontext() as context:
                context.prec=50;value=self.evaluate(self.parsed[formula],sheet)
            self.cache[key]=value;return value
        except (ArithmeticError,IndexError,TypeError) as exc:raise FormulaError(type(exc).__name__) from exc
        finally:self.active.remove(key)

    def reference(self,sheet,text):
        if '!' in text:sheet,text=text.rsplit('!',1);sheet=sheet.strip("'").replace("''", "'")
        text=text.replace('$','')
        if sheet not in self.cells:raise FormulaError('unknown worksheet')
        if ':' not in text:return self.value(sheet,text)
        first,last=text.split(':');a=re.fullmatch(r'([A-Z]+)(\d*)',first);b=re.fullmatch(r'([A-Z]+)(\d*)',last)
        if not a or not b:raise FormulaError('invalid range')
        r1=int(a[2] or 1);r2=int(b[2] or self.sizes[sheet]);c1=col_number(a[1]);c2=col_number(b[1])
        if min(r1,r2,c1,c2)<1 or r2<r1 or c2<c1 or (r2-r1+1)*(c2-c1+1)>300000:raise FormulaError('range limit')
        return Range(self,sheet,c1,c2,r1,r2,not bool(a[2]))

    def evaluate(self,node,sheet):
        self.steps+=1
        if self.steps>5000000:raise FormulaError('formula work budget exceeded')
        kind=node[0]
        if kind=='value':return node[1]
        if kind=='ref':return self.reference(sheet,node[1])
        if kind=='unary':return number(self.evaluate(node[2],sheet))*(1 if node[1]=='+' else -1)
        if kind=='binary':
            op=node[1];left=self.evaluate(node[2],sheet);right=self.evaluate(node[3],sheet)
            if op=='&':return str(left or '')+str(right or '')
            if op in ('=','<>','<','>','<=','>='):
                try:a,b=number(left),number(right)
                except FormulaError:a,b=str(left or '').casefold(),str(right or '').casefold()
                return {'=':operator.eq,'<>':operator.ne,'<':operator.lt,'>':operator.gt,'<=':operator.le,'>=':operator.ge}[op](a,b)
            a,b=number(left),number(right)
            if op=='+':return a+b
            if op=='-':return a-b
            if op=='*':return a*b
            if op=='/':return a/b
            if op=='^' and b==int(b) and abs(b)<=12:return a**int(b)
            raise FormulaError('unsupported power')
        name,args=node[1:]
        if name=='IF':
            if len(args)!=3:raise FormulaError('IF requires three arguments')
            return self.evaluate(args[1] if self.evaluate(args[0],sheet) else args[2],sheet)
        if name=='IFERROR':
            try:return self.evaluate(args[0],sheet)
            except FormulaError as exc:
                if 'circular' in str(exc):raise
                return self.evaluate(args[1],sheet)
        values=[self.evaluate(a,sheet) for a in args]
        def flat(v):return v.flat() if isinstance(v,Range) else [v]
        if name in ('SUM','AVERAGE','MIN','MAX','COUNTA','LARGE'):
            raw=[x for v in values[:1] if name=='LARGE' for x in flat(v)] if name=='LARGE' else [x for v in values for x in flat(v)]
            if name=='COUNTA':return sum(x not in (None,'') for x in raw)
            nums=[number(x) for x in raw if isinstance(x,(int,float,Decimal)) and not isinstance(x,bool)]
            if name=='SUM':return sum(nums,Decimal(0))
            if not nums:raise FormulaError('no numeric values')
            if name=='AVERAGE':return sum(nums,Decimal(0))/len(nums)
            if name=='MIN':return min(nums)
            if name=='MAX':return max(nums)
            if name=='LARGE':return sorted(nums,reverse=True)[int(number(values[1]))-1]
        if name in ('COUNTIF','SUMIF','AVERAGEIF','COUNTIFS'):
            if name=='COUNTIFS':
                if len(values)%2:raise FormulaError('invalid COUNTIFS arguments')
                pairs=[(flat(values[i]),values[i+1]) for i in range(0,len(values),2)]
                if len({len(p[0]) for p in pairs})!=1:raise FormulaError('mismatched criterion ranges')
                return sum(all(self.criterion(items[i],criterion) for items,criterion in pairs) for i in range(len(pairs[0][0])))
            source=flat(values[0]);criterion=values[1]
            if isinstance(values[0],Range) and values[0].whole_column and criterion=='':raise FormulaError('unbounded blank criterion')
            mask=[self.criterion(v,criterion) for v in source]
            if name=='COUNTIF':return sum(mask)
            target=flat(values[2]) if len(values)>2 else source
            if len(target)!=len(mask):raise FormulaError('mismatched sum range')
            nums=[number(v) for v,keep in zip(target,mask) if keep and isinstance(v,(int,float,Decimal))]
            if name=='SUMIF':return sum(nums,Decimal(0))
            if not nums:raise FormulaError('no average matches')
            return sum(nums,Decimal(0))/len(nums)
        if name=='SUMPRODUCT':
            arrays=[flat(v) for v in values]
            if len({len(a) for a in arrays})!=1:raise FormulaError('mismatched product ranges')
            total=Decimal(0)
            for row in zip(*arrays):
                value=Decimal(1)
                for item in row:value*=number(item) if isinstance(item,(int,float,Decimal)) else 0
                total+=value
            return total
        if name=='VLOOKUP':
            if len(values)<4 or values[3] is not False:raise FormulaError('only exact VLOOKUP supported')
            if not isinstance(values[1],Range):raise FormulaError('lookup requires a range')
            for row in values[1].grid():
                if self.criterion(row[0],values[0]):return row[int(number(values[2]))-1]
            raise FormulaError('lookup value missing')
        if name=='MATCH':
            if len(values)<3 or number(values[2])!=0:raise FormulaError('only exact MATCH supported')
            for i,v in enumerate(flat(values[1]),1):
                if self.criterion(v,values[0]):return i
            raise FormulaError('match value missing')
        if name=='INDEX':
            if not isinstance(values[0],Range):raise FormulaError('INDEX requires a range')
            return values[0].grid()[int(number(values[1]))-1][int(number(values[2]))-1 if len(values)>2 else 0]
        if name=='ROUND':return number(values[0]).quantize(Decimal(1).scaleb(-int(number(values[1]))),rounding=ROUND_HALF_UP)
        if name=='TODAY' and not values:return Decimal((self.as_of-date(1899,12,30)).days)
        if name=='DATEVALUE':return Decimal((date.fromisoformat(str(values[0]))-date(1899,12,30)).days)
        raise FormulaError('unsupported function '+name)

    @staticmethod
    def criterion(value,criterion):
        text=str(criterion);match=re.match(r'^(<=|>=|<>|=|<|>)(.*)$',text)
        op,target=match.groups() if match else ('=',text)
        try:left,right=number(value),number(target)
        except FormulaError:left,right=str(value or '').casefold(),str(target).casefold()
        return {'=':operator.eq,'<>':operator.ne,'<':operator.lt,'>':operator.gt,'<=':operator.le,'>=':operator.ge}[op](left,right)
