import unittest
from app.python_worker import run_python


class PythonWorkerTests(unittest.TestCase):
    def test_decimal_calculation_and_data_projection(self):
        r=run_python('result = sum(num(row["price"])*num(row["qty"]) for row in data)',
                     [{'price':'0.1','qty':'3'},{'price':'0.2','qty':'2'}])
        self.assertEqual(r['result'],'0.7');self.assertEqual(r['isolation'],'bubblewrap')
    def test_file_network_import_and_introspection_are_rejected(self):
        for code in ('result=open("/etc/passwd").read()','import os\nresult=os.environ',
                     'import socket\nresult=socket.socket()','result=(1).__class__.__mro__',
                     "result=statistics.sys.modules['builtins'].eval('1+2')",'from statistics import sys\nresult=sys.platform'):
            with self.subTest(code=code),self.assertRaises(ValueError):run_python(code,[])
    def test_unbounded_loops_and_large_powers_are_rejected(self):
        for code in ('while True: pass','result=2**100000000'):
            with self.assertRaises(ValueError):run_python(code,[])
    def test_nonfinite_decimal_results_are_rejected(self):
        with self.assertRaises(ValueError):run_python('result=Decimal("NaN")',[])
