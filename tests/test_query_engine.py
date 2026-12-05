import unittest
from app.query_engine import execute


class QueryEngineTests(unittest.TestCase):
    def setUp(self):
        self.tables={
            'stock':{'columns':['SKU','Category','Shelf Qty','Stockroom Qty','Reorder Point','Supplier ID','Price'],
                     'rows':[['a','Beverages','2','3','12','s1','10.25'],['b','Food','10','2','8','s2','5.00'],['c','Beverages','1','0','9','s1','11.00']]},
            'suppliers':{'columns':['Supplier ID','Name','Lead Time'], 'rows':[['s1','North Supply','3'],['s2','South Supply','2']]}}

    def test_derive_join_filter_and_rank(self):
        result=execute({'source':'stock',
            'derive':[{'name':'Stock','expr':{'op':'add','args':[{'col':'Shelf Qty'},{'col':'Stockroom Qty'}]}},
                      {'name':'Shortage','expr':{'op':'max','args':[{'value':'0'},{'op':'sub','args':[{'col':'Reorder Point'},{'col':'Stock'}]}]}}],
            'joins':[{'table':'suppliers','left_on':'Supplier ID','right_on':'Supplier ID','prefix':'supplier'}],
            'filters':[{'column':'Shortage','op':'gt','value':'0'}],
            'order_by':[{'column':'Shortage','direction':'desc'}], 'limit':2,
            'columns':['SKU','Shortage','supplier.Name','supplier.Lead Time']},self.tables)
        self.assertEqual([r['SKU'] for r in result['rows']],['c','a'])
        self.assertEqual(result['rows'][0]['Shortage'],'8')
        self.assertEqual(result['rows'][0]['supplier.Name'],'North Supply')
        self.assertEqual(result['matched_rows'],2)

    def test_filtered_grouped_aggregation_is_decimal_exact(self):
        result=execute({'source':'stock','filters':[{'column':'Category','op':'eq','value':'beverages'}],
            'group_by':['Category'],'aggregates':[{'op':'sum','column':'Price','as':'Total'},{'op':'count','as':'Products'}]},self.tables)
        self.assertEqual(result['rows'],[{'Category':'Beverages','Total':'21.25','Products':2}])

    def test_duplicate_join_keys_are_rejected(self):
        self.tables['suppliers']['rows'].append(['s1','Conflicting supplier','7'])
        with self.assertRaisesRegex(ValueError,'duplicate'):
            execute({'source':'stock','joins':[{'table':'suppliers','left_on':'Supplier ID','right_on':'Supplier ID','prefix':'s'}]},self.tables)

    def test_missing_numeric_cells_are_not_zero(self):
        self.tables['stock']['rows'][0][-1]='UNAVAILABLE_FORMULA_CACHE'
        with self.assertRaises(ValueError):
            execute({'source':'stock','aggregates':[{'op':'sum','column':'Price','as':'Total'}]},self.tables)

    def test_unknown_plan_steps_and_executable_strings_are_rejected(self):
        with self.assertRaises(ValueError):execute({'source':'stock','sql':'DROP TABLE stock'},self.tables)
        with self.assertRaises(ValueError):execute({'source':'stock','derive':[{'name':'x','expr':'__import__("os")'}]},self.tables)

    def test_comparison_labels_are_computed_from_numeric_values(self):
        result=execute({'source':'stock','derive':[{'name':'Stock level','expr':{'compare':[{'col':'Shelf Qty'},{'col':'Reorder Point'}],
            'labels':['below','at','above']}}],'columns':['SKU','Stock level']},self.tables)
        self.assertEqual([r['Stock level'] for r in result['rows']],['below','above','below'])

    def test_invalid_numeric_sort_does_not_fall_back_to_text(self):
        self.tables['stock']['rows'][0][-1]='UNAVAILABLE_FORMULA_CACHE'
        with self.assertRaises(ValueError):execute({'source':'stock','order_by':[{'column':'Price','direction':'desc'}]},self.tables)
