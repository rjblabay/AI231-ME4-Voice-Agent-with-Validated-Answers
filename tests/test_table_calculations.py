"""Complete-table calculations must never turn incomplete evidence into totals."""
from copy import deepcopy
from decimal import Decimal, localcontext
import hashlib
from pathlib import Path
import tempfile
import unittest

from app.table_calculations import TableCalculations


class Store:
    def __init__(self, rows, kind='csv'):
        self.items = []
        if kind == 'csv':
            for n, cells in enumerate(rows, 1):
                self.items.append(self.evidence(n, (n - 1) // 200 + 1,
                                                {'cells': cells, 'row': n,
                                                 'line_start': n, 'line_end': n}, 'table_row'))
        else:
            self.items.append(self.evidence(1, 3, {'rows': rows, 'table': 2}, 'table'))
        units = max((r['unit'] for r in self.items), default=1)
        self.report = {'generation': 1, 'status': 'ready', 'files': [
            {'file_id': 'f', 'state': 'extracted', 'indexed_units': units,
             'total_units': units, 'coverage_gaps': []}]}

    @staticmethod
    def evidence(n, unit, data, kind):
        return {'id': 'e' + str(n), 'collection_id': 'c', 'generation': 1,
                'file_id': 'f', 'unit': unit, 'segment': n, 'kind': kind,
                'text': '', 'data': data,
                'locator': {'source_path': 'archive/data', 'archive_chain': ['archive'],
                            'line_start': n, 'line_end': n}}

    def records(self, collection_id, kinds=None):
        for item in self.items:
            if kinds is None or item['kind'] in kinds:
                yield deepcopy(item)

    def status(self, collection_id):
        return deepcopy(self.report)

    def read(self, evidence_id):
        return next(deepcopy(r) for r in self.items if r['id'] == evidence_id)


class TableCalculationTests(unittest.TestCase):
    def test_all_451_rows_across_batches_and_resolvable_citations(self):
        store = Store([['group', 'amount']] + [['a', str(i)] for i in range(1, 452)])
        calc = TableCalculations(store)
        tables = calc.list_tables('c')
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0]['table_id'], 'f:csv')
        self.assertEqual(tables[0]['total_data_rows'], 451)
        result = calc.calculate('c', 'f:csv', 'sum', 'amount')
        self.assertEqual(result['result'], str(sum(range(1, 452))))
        self.assertEqual((result['total_data_rows'], result['matched_rows'], result['rows_used']), (451, 451, 451))
        self.assertEqual(len(result['citations']), 452)
        for citation in result['citations']:
            self.assertEqual(store.read(citation['evidence_id'])['locator'], citation['locator'])
        self.assertIn('first row', result['header_assumption'].lower())
        self.assertTrue(result['coverage']['complete'])

    def test_operations_and_text_and_numeric_filters(self):
        calc = TableCalculations(Store([['team', 'amount'], ['a', '1.1'], ['b', '2.2'], ['a', '3.3']]))
        filters = [{'column': 'team', 'op': 'eq', 'value': 'a'},
                   {'column': 2, 'op': 'gte', 'value': '2'}]
        for op, expected in [('sum', '3.3'), ('mean', '3.3'), ('min', '3.3'), ('max', '3.3'), ('count', '1')]:
            with self.subTest(op=op):
                result = calc.calculate('c', 'f:csv', op, 2, filters)
                self.assertEqual(Decimal(result['result']), Decimal(expected))
                self.assertEqual(result['filters'], filters)
                self.assertEqual(result['matched_rows'], 1)
                self.assertEqual(len(result['citations']), 4)
        self.assertEqual(calc.calculate('c', 'f:csv', 'mean', 2)['result'], '2.2')

    def test_count_accepts_text_and_empty_match_is_not_a_missing_value(self):
        calc = TableCalculations(Store([['name'], ['a'], ['b']]))
        self.assertEqual(calc.calculate('c', 'f:csv', 'count')['result'], '2')
        filters = [{'column': 1, 'op': 'eq', 'value': 'absent'}]
        self.assertEqual(calc.calculate('c', 'f:csv', 'count', filters=filters)['result'], '0')
        numeric = TableCalculations(Store([['value'], ['1']]))
        filters = [{'column': 1, 'op': 'gt', 'value': '2'}]
        self.assertEqual(numeric.calculate('c', 'f:csv', 'sum', 1, filters)['result'], '0')
        for op in ('mean', 'min', 'max'):
            with self.subTest(op=op), self.assertRaises(ValueError):
                numeric.calculate('c', 'f:csv', op, 1, filters)

    def test_header_mode_none_keeps_first_numeric_row(self):
        calc = TableCalculations(Store([['1', '2'], ['3', '4']]))
        self.assertEqual(calc.calculate('c', 'f:csv', 'sum', 2, header_mode='none')['result'], '6')
        self.assertEqual(calc.calculate('c', 'f:csv', 'count', header_mode='none')['result'], '2')
        self.assertEqual(calc.calculate('c', 'f:csv', 'sum', 2)['result'], '4')

    def test_headers_require_exact_unambiguous_names_or_one_based_index(self):
        calc = TableCalculations(Store([['x', 'x', 'Name'], ['1', '2', '3']]))
        for column in ('x', 'name', 0, -1, 4, True, 1.0, None):
            with self.subTest(column=column), self.assertRaises(ValueError):
                calc.calculate('c', 'f:csv', 'sum', column)
        self.assertEqual(calc.calculate('c', 'f:csv', 'sum', 'Name')['result'], '3')

    def test_invalid_numbers_are_rejected_even_on_filtered_out_rows(self):
        for value in ('', '1,000', '1,2', 'NaN', 'Infinity', '1_000', '$4', '12%', '1e3', None, True, 1.2):
            with self.subTest(value=value), self.assertRaises(ValueError):
                calc = TableCalculations(Store([['team', 'amount'], ['a', '2'], ['b', value]]))
                calc.calculate('c', 'f:csv', 'sum', 2, [{'column': 1, 'op': 'eq', 'value': 'a'}])

    def test_inconsistent_or_missing_csv_rows_are_rejected(self):
        for rows in ([['x', 'y'], ['1']], [['x'], []], [['x'], ['1', '2']]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                TableCalculations(Store(rows)).calculate('c', 'f:csv', 'count')
        store = Store([['x'], ['1'], ['2']])
        store.items[2]['data']['row'] = 4
        with self.assertRaises(ValueError):
            TableCalculations(store).calculate('c', 'f:csv', 'count')

    def test_incomplete_file_is_rejected(self):
        for change in ({'state': 'processing'}, {'indexed_units': 0}, {'total_units': None},
                       {'coverage_gaps': ['table_cell_limit']}, {'state': 'partial'}):
            store = Store([['v'], ['1']])
            store.report['files'][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                TableCalculations(store).calculate('c', 'f:csv', 'sum', 1)

    def test_unrelated_visual_gaps_do_not_block_native_csv(self):
        store = Store([['v'], ['1']])
        store.report['status'] = 'partial'
        store.report['files'][0].update(state='partial', coverage_gaps=['figure_semantics_not_interpreted', 'ocr_timeout', 'ocr_low_confidence'])
        store.report['files'].append({'file_id': 'other', 'state': 'processing'})
        self.assertEqual(TableCalculations(store).calculate('c', 'f:csv', 'sum', 1)['result'], '1')

    def test_pdf_pptx_table_identity_and_relevant_coverage(self):
        for source in ('report.pdf', 'slides.pptx'):
            store = Store([['v'], ['2'], ['4']], kind='table')
            store.items[0]['locator'].update(source_path=source, page=3, table=2)
            calc = TableCalculations(store)
            self.assertEqual(calc.list_tables('c')[0]['table_id'], 'f:unit:3:table:2')
            result = calc.calculate('c', 'f:unit:3:table:2', 'mean', 'v')
            self.assertEqual(result['result'], '3')
            self.assertEqual(len(result['citations']), 1)
            store.report['files'][0]['coverage_gaps'] = ['ocr_timeout']
            with self.assertRaises(ValueError):
                calc.calculate('c', 'f:unit:3:table:2', 'sum', 1)

    def test_rejects_invalid_operations_filters_and_unknown_tables(self):
        calc = TableCalculations(Store([['v'], ['1']]))
        for kwargs in ({'operation': 'eval'}, {'table_id': 'absent'}, {'filters': {}},
                       {'filters': [{'column': 1, 'op': 'contains', 'value': '1'}]},
                       {'filters': [{'column': 1, 'op': 'gt', 'value': 'NaN'}]},
                       {'filters': [{'column': 1, 'op': 'eq'}]}, {'header_mode': 'auto'}):
            args = {'table_id': 'f:csv', 'operation': 'count', **kwargs}
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                calc.calculate('c', **args)

    def test_csv_file_errors_and_source_changes_block_totals(self):
        for change in ({'error': 'ValueError'}, {'coverage_gaps': ['sourcechanged']},
                       {'coverage_gaps': ['source_changed']}, {'coverage_gaps': ['unit_error']},
                       {'coverage_gaps': ['table_detection_error']}):
            store = Store([['v'], ['1']])
            store.report['files'][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                TableCalculations(store).calculate('c', 'f:csv', 'count')

    def test_all_comparison_operators_and_numeric_equality(self):
        calc = TableCalculations(Store([['v'], ['1'], ['2'], ['3']]))
        for op, value, expected in [('eq', 2, 1), ('ne', 2, 2), ('gt', '2', 1),
                                    ('gte', '2', 2), ('lt', '2', 1), ('lte', '2', 2)]:
            filters = [{'column': 1, 'op': op, 'value': value}]
            with self.subTest(op=op):
                self.assertEqual(calc.calculate('c', 'f:csv', 'count', filters=filters)['result'], str(expected))

    def test_generation_or_coverage_change_aborts_calculation(self):
        store = Store([['v'], ['1']])
        store.items[1]['generation'] = 2
        with self.assertRaises(ValueError):
            TableCalculations(store).calculate('c', 'f:csv', 'count')
        store.items[1]['generation'] = 1
        original = store.records
        def changing_records(*args, **kwargs):
            yield from original(*args, **kwargs)
            store.report['generation'] = 2
        store.records = changing_records
        with self.assertRaises(ValueError):
            TableCalculations(store).calculate('c', 'f:csv', 'count')

    def test_index_revision_is_reported_and_same_generation_replacement_aborts(self):
        store = Store([['v'], ['1']])
        store.report['index_revision'] = 'collection-before'
        store.report['files'][0]['index_revision'] = 'file-before'
        result = TableCalculations(store).calculate('c', 'f:csv', 'sum', 1)
        self.assertEqual(result['coverage']['index_revision'], 'collection-before')
        self.assertEqual(result['coverage']['file_index_revision'], 'file-before')
        for scope in ('collection', 'file'):
            with self.subTest(scope=scope):
                changed = Store([['v'], ['1']])
                changed.report['index_revision'] = 'collection-before'
                changed.report['files'][0]['index_revision'] = 'file-before'
                original = changed.records
                def replacing_records(*args, **kwargs):
                    yield from original(*args, **kwargs)
                    changed.items[1]['data']['cells'] = ['999']
                    if scope == 'collection':
                        changed.report['index_revision'] = 'collection-after'
                    else:
                        changed.report['files'][0]['index_revision'] = 'file-after'
                changed.records = replacing_records
                with self.assertRaisesRegex(ValueError, 'changed during calculation'):
                    TableCalculations(changed).calculate('c', 'f:csv', 'sum', 1)

    def test_native_geometry_ignores_unrelated_ocr_but_rejects_extraction_errors(self):
        store = Store([['v'], ['2'], ['4']], kind='table')
        store.items[0]['data']['method'] = 'native_geometry'
        store.report['files'][0].update(state='partial', coverage_gaps=['ocr_low_confidence'])
        calc = TableCalculations(store)
        self.assertTrue(calc.list_tables('c')[0]['coverage']['complete'])
        self.assertEqual(calc.calculate('c', 'f:unit:3:table:2', 'sum', 1)['result'], '6')
        for gap in ('table_detection_error', 'unit_error', 'sourcechanged', 'table_cell_limit'):
            with self.subTest(gap=gap):
                store.report['files'][0]['coverage_gaps'] = ['ocr_low_confidence', gap]
                with self.assertRaises(ValueError):
                    calc.calculate('c', 'f:unit:3:table:2', 'sum', 1)

    def test_ocr_derived_tables_remain_blocked_even_without_file_gaps(self):
        for method in ('ocr', 'ocr_table', 'native_geometry_with_ocr'):
            with self.subTest(method=method):
                store = Store([['v'], ['2']], kind='table')
                store.items[0]['data']['method'] = method
                with self.assertRaisesRegex(ValueError, 'OCR table coverage is uncertain'):
                    TableCalculations(store).calculate('c', 'f:unit:3:table:2', 'sum', 1)

    def test_stale_file_is_rejected_despite_matching_unit_counts(self):
        store = Store([['v'], ['10']])
        store.report['files'][0]['index_caught_up'] = False
        calculator = TableCalculations(store)
        self.assertFalse(calculator.list_tables('c')[0]['coverage']['complete'])
        with self.assertRaises(ValueError):
            calculator.calculate('c', 'f:csv', 'sum', 1)

    def test_source_revisions_are_reported_and_changes_abort_calculation(self):
        store = Store([['v'], ['10']])
        store.report['source_revision'] = 'collection-source-before'
        store.report['files'][0]['source_revision'] = 'file-source-before'
        result = TableCalculations(store).calculate('c', 'f:csv', 'sum', 1)
        self.assertEqual(result['coverage']['source_revision'], 'collection-source-before')
        self.assertEqual(result['coverage']['file_source_revision'], 'file-source-before')
        for scope in ('collection', 'file'):
            with self.subTest(scope=scope):
                changed = Store([['v'], ['10']])
                changed.report['source_revision'] = 'collection-source-before'
                changed.report['files'][0]['source_revision'] = 'file-source-before'
                original = changed.records
                def replacing_source(*args, **kwargs):
                    yield from original(*args, **kwargs)
                    target = changed.report if scope == 'collection' else changed.report['files'][0]
                    target['source_revision'] = 'source-after'
                changed.records = replacing_source
                with self.assertRaisesRegex(ValueError, 'changed during calculation'):
                    TableCalculations(changed).calculate('c', 'f:csv', 'sum', 1)

    def test_file_freshness_does_not_require_other_files_to_be_caught_up(self):
        store = Store([['v'], ['10']])
        store.report['index_caught_up'] = False
        store.report['files'][0]['index_caught_up'] = True
        store.report['files'].append({'file_id': 'other', 'index_caught_up': False})
        self.assertEqual(TableCalculations(store).calculate('c', 'f:csv', 'sum', 1)['result'], '10')

    def test_real_store_rejects_replaced_source_unit_until_resynced(self):
        from app.collections import Collections
        from app.document_pipeline import Documents
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            docs = Documents(root / 'documents')
            docs.register('c', 'f', 'invoice.csv', 'a' * 64, 'csv')
            def save(value):
                docs.save('c', 'f', 1, {'locator': {'source_path': 'invoice.csv'},
                          'segments': [{'kind': 'table_row', 'row': 1, 'cells': ['Amount']},
                                       {'kind': 'table_row', 'row': 2, 'cells': [value]}],
                          'assets': [], 'gaps': []})
                docs.finish('c', 'f', 1, {})
            save('10')
            store = Collections(root / 'collections', docs)
            store.sync('c')
            calculator = TableCalculations(store)
            self.assertEqual(calculator.calculate('c', 'f:csv', 'sum', 'Amount')['result'], '10')
            save('99')
            with self.assertRaises(ValueError):
                calculator.calculate('c', 'f:csv', 'sum', 'Amount')
            store.sync('c')
            self.assertEqual(calculator.calculate('c', 'f:csv', 'sum', 'Amount')['result'], '99')

    def test_real_csv_extraction_index_and_citations_across_batches(self):
        from app.collections import Collections
        from app.document_pipeline import Documents
        from app.document_extract import extract
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'data.csv'
            path.write_text('name,value\n' + ''.join('row%d,%d\n' % (n, n) for n in range(1, 452)))
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            docs = Documents(root / 'documents')
            docs.register('c', 'f', 'archive/data.csv', sha, 'csv')
            extract({'import_id': 'c', 'file_id': 'f', 'kind': 'csv', 'path': str(path),
                     'source_path': 'archive/data.csv', 'archive_chain': ['archive'],
                     'sha256': sha, 'output_root': str(docs.root)})
            store = Collections(root / 'collections', docs)
            store.sync('c')
            result = TableCalculations(store).calculate('c', 'f:csv', 'sum', 'value')
            self.assertEqual(result['result'], '101926')
            self.assertEqual(result['rows_used'], 451)
            self.assertEqual(len(result['citations']), 452)
            self.assertEqual({store.read(c['evidence_id'])['unit'] for c in result['citations']}, {1, 2, 3})
            for citation in result['citations']:
                self.assertEqual(citation['locator'], store.read(citation['evidence_id'])['locator'])

    def test_sum_is_exact_and_independent_of_decimal_context(self):
        calc = TableCalculations(Store([['v'], ['123456789012345678901234567890.01'], ['0.02']]))
        with localcontext() as ctx:
            ctx.prec = 3
            result = calc.calculate('c', 'f:csv', 'sum', 1)
        self.assertEqual(result['result'], '123456789012345678901234567890.03')


if __name__ == '__main__':
    unittest.main()
