"""Compile and run calculation Python in an empty, network-isolated namespace."""
import ast,hashlib,json,math,os,selectors,shutil,subprocess,time
from pathlib import Path

MODULES={'math','statistics','decimal'}
MEMBERS={'math':set('sqrt sin cos tan asin acos atan atan2 log log10 log2 exp fabs floor ceil trunc pi e tau isfinite fsum prod factorial comb perm gcd lcm degrees radians hypot'.split()),
         'statistics':set('mean fmean median median_low median_high mode multimode pstdev pvariance stdev variance quantiles correlation covariance linear_regression harmonic_mean geometric_mean'.split()),
         'decimal':{'Decimal','ROUND_HALF_UP','ROUND_HALF_EVEN'}}
METHODS=set('get items keys values append extend sort copy count index strip lower upper casefold replace split join startswith endswith quantize sqrt scaleb is_finite'.split())
FORBIDDEN={'open','eval','exec','compile','input','getattr','setattr','delattr','globals','locals','vars','dir','type','object','help','breakpoint','exit','quit'}


def validate(code):
    if not isinstance(code,str) or not code.strip() or len(code)>20000:raise ValueError('Python code size limit')
    tree=ast.parse(code,mode='exec')
    aliases={'math':'math','statistics':'statistics'}
    for item in ast.walk(tree):
        if isinstance(item,ast.Import):
            for a in item.names:aliases[a.asname or a.name]=a.name
    if len(list(ast.walk(tree)))>2000:raise ValueError('Python syntax budget exceeded')
    allowed=(ast.Module,ast.Assign,ast.AugAssign,ast.Expr,ast.For,ast.If,ast.FunctionDef,ast.arguments,ast.arg,ast.Return,
             ast.Import,ast.ImportFrom,ast.alias,ast.Name,ast.Load,ast.Store,ast.Constant,ast.List,ast.Tuple,ast.Dict,ast.Set,
             ast.Subscript,ast.Slice,ast.Call,ast.keyword,ast.Attribute,ast.BinOp,ast.UnaryOp,ast.BoolOp,ast.Compare,
             ast.IfExp,ast.ListComp,ast.DictComp,ast.SetComp,ast.GeneratorExp,ast.comprehension,ast.Add,ast.Sub,ast.Mult,
             ast.Div,ast.FloorDiv,ast.Mod,ast.Pow,ast.USub,ast.UAdd,ast.Not,ast.And,ast.Or,ast.Eq,ast.NotEq,ast.Lt,ast.LtE,
             ast.Gt,ast.GtE,ast.In,ast.NotIn,ast.Is,ast.IsNot,ast.Pass,ast.Break,ast.Continue)
    for node in ast.walk(tree):
        if not isinstance(node,allowed):raise ValueError('Unsupported Python syntax: '+type(node).__name__)
        if isinstance(node,ast.Name) and (node.id.startswith('_') or node.id in FORBIDDEN):raise ValueError('Forbidden Python name')
        if isinstance(node,ast.Attribute):
            module=aliases.get(node.value.id) if isinstance(node.value,ast.Name) else None
            if node.attr.startswith('_') or node.attr not in (MEMBERS.get(module,set()) if module else METHODS):
                raise ValueError('Python attribute capability is prohibited')
        if isinstance(node,ast.Import) and any(a.name not in MODULES for a in node.names):raise ValueError('Unsupported Python import')
        if isinstance(node,ast.ImportFrom) and (node.level or node.module not in MODULES or any(a.name not in MEMBERS.get(node.module,set()) for a in node.names)):
            raise ValueError('Unsupported Python import')
        if isinstance(node,ast.FunctionDef) and (node.name.startswith('_') or node.decorator_list):raise ValueError('Unsupported Python function')
        if isinstance(node,ast.Pow):pass
        if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Pow):
            if not isinstance(node.right,ast.Constant) or type(node.right.value) is not int or abs(node.right.value)>12:
                raise ValueError('Python power budget exceeded')
    return tree


def run_python(code,data):
    validate(code)
    if not shutil.which('bwrap'):raise ValueError('Isolated Python execution is unavailable: bubblewrap is required')
    payload=json.dumps({'code':code,'data':data},allow_nan=False).encode()
    if len(payload)>8_000_000:raise ValueError('Python input size limit')
    worker=Path(__file__).with_name('python_sandbox.py').resolve()
    command=['bwrap','--unshare-all','--die-with-parent','--new-session','--cap-drop','ALL',
        '--ro-bind','/usr','/usr','--ro-bind','/lib','/lib','--ro-bind',str(worker),'/worker.py',
        '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--clearenv','--setenv','PATH','/usr/bin',
        '--setenv','HOME','/tmp','--chdir','/tmp','/usr/bin/python3','-I','-S','/worker.py']
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env={'PATH':'/usr/bin:/bin'},close_fds=True)
    outputs={'out':bytearray(),'err':bytearray()};deadline=time.monotonic()+6
    try:
        with selectors.DefaultSelector() as selector:
            os.set_blocking(process.stdin.fileno(),False)
            selector.register(process.stdin,selectors.EVENT_WRITE,'in');sent=0
            selector.register(process.stdout,selectors.EVENT_READ,'out');selector.register(process.stderr,selectors.EVENT_READ,'err')
            while selector.get_map():
                if time.monotonic()>deadline:raise ValueError('Python calculation exceeded its wall-time limit')
                for key,_ in selector.select(.1):
                    if key.data=='in':
                        sent+=os.write(process.stdin.fileno(),payload[sent:sent+8192])
                        if sent==len(payload):selector.unregister(process.stdin);process.stdin.close()
                        continue
                    block=key.fileobj.read1(8192)
                    if not block:selector.unregister(key.fileobj);continue
                    outputs[key.data].extend(block)
                    if len(outputs[key.data])>(1_000_000 if key.data=='out' else 64000):raise ValueError('Python output size limit')
        process.wait(timeout=max(.1,deadline-time.monotonic()))
        if process.returncode:raise ValueError('Isolated Python failed or exceeded its resource limits')
    finally:
        if process.poll() is None:process.kill();process.wait()
        process.stdin.close()
        process.stdout.close();process.stderr.close()
    def invalid(value):raise ValueError('Nonfinite Python output')
    value=json.loads(outputs['out'],parse_constant=invalid)
    def checked(item,depth=0):
        if depth>32:raise ValueError('Python output nesting limit')
        if isinstance(item,float) and not math.isfinite(item):raise ValueError('Nonfinite Python output')
        if isinstance(item,str) and item.casefold() in {'nan','infinity','-infinity','inf','-inf'}:raise ValueError('Nonfinite Python output')
        if isinstance(item,dict):
            for k,v in item.items():
                if not isinstance(k,str):raise ValueError('Invalid Python output key')
                checked(v,depth+1)
        elif isinstance(item,list):
            for v in item:checked(v,depth+1)
        elif item is not None and not isinstance(item,(str,int,float,bool)):raise ValueError('Invalid Python output type')
    if not isinstance(value,dict) or set(value)-{'result','logs','python','error'}:raise ValueError('Invalid Python result envelope')
    if 'error' in value and not isinstance(value['error'],str):raise ValueError('Invalid Python error envelope')
    if 'error' not in value and ('result' not in value or not isinstance(value.get('logs'),str) or not isinstance(value.get('python'),str)):
        raise ValueError('Incomplete Python success envelope')
    checked(value)
    if 'error' in value:raise ValueError('Python calculation failed: '+value['error'])
    return {**value,'code_sha256':hashlib.sha256(code.encode()).hexdigest(),'isolation':'bubblewrap',
            'limits':{'wall_seconds':6,'cpu_seconds':3,'address_space_mib':256,'network':False,'host_home_mounted':False}}
