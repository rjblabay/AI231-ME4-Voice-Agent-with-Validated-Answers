import unittest
from datetime import date
from decimal import Decimal
from app.excel_formulas import Workbook,FormulaError


class FormulaTests(unittest.TestCase):
    def setUp(self):
        self.book=Workbook({'Stock':{'A1':{'value':'Qty'},'B1':{'value':'Supplier'},
            'A2':{'value':2},'B2':{'value':'s1'},'C2':{'formula':'A2+3'},
            'D2':{'formula':'IF(C2<10,10-C2,0)'},'E2':{'formula':'VLOOKUP(B2,Suppliers!A:B,2,FALSE)'},
            'F2':{'formula':'SUM(A2:C2)'},'G2':{'formula':'COUNTIF(B2:B3,"s1")'},
            'H2':{'formula':'DATEVALUE("2026-12-10")-TODAY()'},'A3':{'value':4},'B3':{'value':'s1'}},
            'Suppliers':{'A1':{'value':'ID'},'B1':{'value':'Name'},'A2':{'value':'s1'},'B2':{'value':'North'}}},as_of=date(2026,12,4))

    def test_arithmetic_cross_sheet_and_lazy_conditionals(self):
        self.assertEqual(self.book.value('Stock','C2'),Decimal(5))
        self.assertEqual(self.book.value('Stock','D2'),Decimal(5))
        self.assertEqual(self.book.value('Stock','E2'),'North')
        self.assertEqual(self.book.value('Stock','F2'),Decimal(7))
        self.assertEqual(self.book.value('Stock','G2'),2)
        self.assertEqual(self.book.value('Stock','H2'),6)

    def test_cycles_and_unsupported_functions_are_explicit(self):
        book=Workbook({'S':{'A1':{'formula':'B1'},'B1':{'formula':'A1'},'C1':{'formula':'WEBSERVICE("https://example.com")'}}})
        with self.assertRaises(FormulaError):book.value('S','A1')
        with self.assertRaises(FormulaError):book.value('S','C1')

    def test_group_functions_and_decimal_rounding(self):
        self.book.cells['Stock']['J2']={'formula':'SUMIF(B2:B3,"s1",A2:A3)'}
        self.book.cells['Stock']['K2']={'formula':'ROUND(1.005,2)'}
        self.assertEqual(self.book.value('Stock','J2'),6)
        self.assertEqual(self.book.value('Stock','K2'),Decimal('1.01'))
