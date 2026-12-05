"""Standalone stdlib-only worker. Only this file is mounted into the sandbox."""
import ast,builtins,contextlib,io,json,math,resource,statistics,sys
from decimal import Decimal,localcontext

resource.setrlimit(resource.RLIMIT_AS,(256*1024**2,256*1024**2))
resource.setrlimit(resource.RLIMIT_CPU,(3,3))
resource.setrlimit(resource.RLIMIT_FSIZE,(1024*1024,1024*1024))
resource.setrlimit(resource.RLIMIT_NOFILE,(32,32))
resource.setrlimit(resource.RLIMIT_NPROC,(16,16))


def num(value):
    if isinstance(value,bool) or value in (None,''):raise ValueError('missing numeric input')
    result=Decimal(str(value))
    if not result.is_finite():raise ValueError('nonfinite numeric input')
    return result


def bounded_range(*args):
    value=range(*args)
    if len(value)>100000:raise ValueError('iteration budget exceeded')
    return value


def imported(name,*args,**kwargs):
    if name not in {'math','statistics','decimal'}:raise ValueError('import prohibited')
    return builtins.__import__(name,*args,**kwargs)


class Logs(io.StringIO):
    def write(self,value):
        if self.tell()+len(value)>20000:raise ValueError('log budget exceeded')
        return super().write(value)


def output(value):
    if isinstance(value,Decimal):
        if not value.is_finite():raise ValueError('nonfinite calculation result')
        return str(value)
    raise TypeError('unsupported output type')


try:
    payload=json.loads(sys.stdin.buffer.read(8_000_001))
    safe={name:getattr(builtins,name) for name in ('abs','min','max','sum','len','enumerate','zip','sorted','reversed','int','str','float','bool','list','tuple','dict','set','round','all','any','print')}
    safe.update(range=bounded_range,__import__=imported)
    namespace={'__builtins__':safe,'data':payload['data'],'num':num,'Decimal':Decimal,'math':math,'statistics':statistics}
    logs=Logs()
    with localcontext() as context,contextlib.redirect_stdout(logs):
        context.prec=100
        exec(compile(payload['code'],'<calculation>','exec'),namespace,namespace)
    if 'result' not in namespace:raise ValueError('program must assign result')
    encoded=json.dumps({'result':namespace['result'],'logs':logs.getvalue(),'python':sys.version.split()[0]},default=output,allow_nan=False)
    if len(encoded)>1_000_000:raise ValueError('output budget exceeded')
    print(encoded)
except Exception as exc:
    print(json.dumps({'error':type(exc).__name__}))
