"""Small exact arithmetic requests execute as Decimal expressions, never eval."""
import ast,re
from decimal import Decimal,localcontext


def calculate(text):
    expression=re.sub(r'^(?:please\s+)?(?:what is|what.s|calculate|compute|evaluate)\s+','',text.strip(),flags=re.I).rstrip(' ?!.')
    for word,value in {'plus':'+','minus':'-','times':'*','multiplied by':'*','divided by':'/','percent of':'/100*'}.items():
        expression=re.sub(r'\b'+word+r'\b',value,expression,flags=re.I)
    expression=re.sub(r'(\d+(?:\.\d+)?)\s*%\s*(?:of\s*)?',r'(\1/100)*',expression)
    expression=expression.replace('×','*').replace('÷','/')
    if not re.fullmatch(r'[0-9\s.+*/%(),\-a-z]+',expression) or not re.search(r'\d',expression):return None
    try:tree=ast.parse(expression,mode='eval')
    except SyntaxError:return None
    if len(list(ast.walk(tree)))>100:return None
    def evaluate(node,depth=0):
        if depth>20:raise ValueError('Arithmetic nesting limit')
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):return Decimal(ast.get_source_segment(expression,node))
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.USub,ast.UAdd)):return evaluate(node.operand,depth+1)*(-1 if isinstance(node.op,ast.USub) else 1)
        if isinstance(node,ast.BinOp):
            a,b=evaluate(node.left,depth+1),evaluate(node.right,depth+1)
            if isinstance(node.op,ast.Add):return a+b
            if isinstance(node.op,ast.Sub):return a-b
            if isinstance(node.op,ast.Mult):return a*b
            if isinstance(node.op,ast.Div):return a/b
            if isinstance(node.op,ast.Pow) and b==int(b) and abs(b)<=12:return a**int(b)
            raise ValueError('Unsupported arithmetic operation')
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and not node.keywords:
            values=[evaluate(x,depth+1) for x in node.args]
            if node.func.id=='sqrt' and len(values)==1:return values[0].sqrt()
            if node.func.id=='abs' and len(values)==1:return abs(values[0])
            if node.func.id=='min':return min(values)
            if node.func.id=='max':return max(values)
        raise ValueError('Not a standalone arithmetic expression')
    try:
        with localcontext() as context:context.prec=100;result=evaluate(tree.body)
    except (ValueError,ArithmeticError):return None
    if not result.is_finite():return None
    answer=expression+' = '+str(result)+'.'
    return {'status':'supported','answer':answer,'speech':answer,'answer_style':'explanation','method':'decimal_arithmetic',
            'expression':expression,'result':str(result),'citations':[],'numeric_policy':'Decimal precision 100; bounded operators'}
