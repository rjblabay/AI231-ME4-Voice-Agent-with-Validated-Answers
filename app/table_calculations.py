"""Deterministic aggregates over complete extracted tables.

Column numbers are one based. The default header mode explicitly assumes the first
row is a header; ``header_mode='none'`` includes it as data. String eq/ne filters
compare exact text; integer/Decimal eq/ne and all ordered filters compare strict
numbers. Decimal literals use a dot with no grouping, exponent, or currency marks.
Rows stream from Collections.records, without sampling or a search-result limit.
Only the required output citations grow with the number of source records.
"""
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
import re


_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)\Z')
_OPERATIONS = {'count', 'sum', 'mean', 'min', 'max'}
_FILTERS = {'eq', 'ne', 'gt', 'gte', 'lt', 'lte'}
_VISUAL_GAPS = {'figure_semantics_not_interpreted', 'vector_visuals_not_interpreted',
                'visual_interpretation_not_performed', 'figure_count_limit','uncached_formula_cells'}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError('Use an unambiguous decimal number as text, integer, or Decimal')
    if isinstance(value, str):
        if not _NUMBER.fullmatch(value):
            raise ValueError('Invalid or ambiguous numeric cell: ' + repr(value))
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError('Numeric values must be finite')
    return result


def _table_id(record):
    if record['kind'] == 'table_row':
        return record['file_id'] + ':csv'
    return (record['file_id'] + ':unit:' + str(record['unit']) + ':table:'
            + str(record['data'].get('table') or record['segment']))


def _rows(record):
    data = record['data']
    if 'ocr' in str(data.get('method', '')).lower():
        raise ValueError('OCR table coverage is uncertain')
    if record['kind'] == 'table_row':
        rows = [data.get('cells')]
    else:
        rows = data.get('rows')
    if not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError('The table has no complete rows')
    for row in rows:
        if not isinstance(row, (list, tuple)) or not row:
            raise ValueError('The table contains an invalid or empty row')
        yield row


def _column(column, header, width):
    if type(column) is int and 1 <= column <= width:
        return column - 1
    if isinstance(column, str) and header is not None:
        matches = [i for i, value in enumerate(header) if value == column]
        if len(matches) == 1:
            return matches[0]
    raise ValueError('Column must be a one-based integer or an exact unambiguous header')


def _native_rows(record):
    return record['kind'] == 'table_row' or record['data'].get('method') == 'native_geometry'


def _coverage(status, file_id, *, allow_ocr_gaps=False):
    files = [f for f in status.get('files', []) if f['file_id'] == file_id]
    if len(files) != 1:
        return {'complete': False, 'file_id': file_id, 'reason': 'Missing unique file status'}
    file = files[0]
    total, indexed = file.get('total_units'), file.get('indexed_units')
    gaps = file.get('coverage_gaps')
    known_gaps = isinstance(gaps, list) and all(isinstance(gap, str) for gap in gaps)
    safe_gaps = known_gaps and all(
        gap in _VISUAL_GAPS or (allow_ocr_gaps and gap.startswith('ocr_')) for gap in gaps)
    finished = file.get('state') in {'extracted', 'ready', 'complete', 'done'}
    if file.get('state') == 'partial' and safe_gaps and gaps:
        finished = True
    complete = (finished and type(total) is int and total > 0
                and type(indexed) is int and indexed == total and safe_gaps and not file.get('error')
                and file.get('index_caught_up', True) is not False)
    return {'complete': bool(complete), 'file_id': file_id, 'state': file.get('state'),
            'total_units': total, 'indexed_units': indexed,
            'coverage_gaps': gaps, 'error': file.get('error'), 'generation': status.get('generation'),
            'index_revision': status.get('index_revision'),
            'file_index_revision': file.get('index_revision'),
            'index_caught_up': file.get('index_caught_up', True),
            'source_revision': status.get('source_revision'),
            'file_source_revision': file.get('source_revision')}


def _add(total, value):
    # Give addition enough digits to preserve both operands exactly, including
    # the carry. Never inherit the process-wide Decimal precision or rounding.
    exponent = min(total.as_tuple().exponent, value.as_tuple().exponent)
    precision = max(total.adjusted(), value.adjusted(), 0) - exponent + 2
    with localcontext() as ctx:
        ctx.prec = max(28, precision)
        ctx.rounding = ROUND_HALF_EVEN
        return total + value


class TableCalculations:
    def __init__(self, store):
        self.store = store

    def list_tables(self, collection_id, *, header_mode='first_row'):
        """Return table identities, columns, row counts, and source coverage.

        Incomplete tables remain discoverable with coverage.complete=False.
        Calculate independently validates completeness before returning a value.
        """
        assumption = self._header_assumption(header_mode)
        status = self.store.status(collection_id)
        tables = {}
        for record in self.store.records(collection_id, kinds=['table_row', 'table']):
            table_id = _table_id(record)
            if table_id not in tables:
                tables[table_id] = {'table_id': table_id, 'file_id': record['file_id'],
                                    'kind': record['kind'], 'columns': None,
                                    'total_data_rows': 0, 'header_assumption': assumption,
                                    'coverage': _coverage(status, record['file_id'], allow_ocr_gaps=_native_rows(record))}
            table = tables[table_id]
            for row in _rows(record):
                if table['columns'] is None:
                    table['columns'] = list(row) if header_mode == 'first_row' else list(range(1, len(row) + 1))
                    if header_mode == 'first_row':
                        continue
                table['total_data_rows'] += 1
        return list(tables.values())

    @staticmethod
    def _header_assumption(mode):
        if mode == 'first_row':
            return 'The first row is assumed to contain column headers and is excluded from data rows.'
        if mode == 'none':
            return 'No header is assumed; every row is included as data.'
        raise ValueError('header_mode must be first_row or none')

    def calculate(self, collection_id, table_id, operation, column=None, filters=None,
                  *, header_mode='first_row'):
        """Calculate over a complete table, or raise ValueError without a result.

        Every row must have the same width. Numeric aggregate/filter columns are
        validated even when another filter excludes the row. Count counts rows.
        An empty match has count/sum zero; mean/min/max are undefined and rejected.
        All scanned evidence, including the header and excluded rows, is cited.
        """
        if not isinstance(operation, str) or operation not in _OPERATIONS:
            raise ValueError('operation must be count, sum, mean, min, or max')
        assumption = self._header_assumption(header_mode)
        filters = [] if filters is None else filters
        if not isinstance(filters, list):
            raise ValueError('filters must be a list')
        for item in filters:
            if (not isinstance(item, dict) or set(item) != {'column', 'op', 'value'}
                    or not isinstance(item['op'], str) or item['op'] not in _FILTERS):
                raise ValueError('Each filter requires column, op, and value with a supported op')
        status = self.store.status(collection_id)
        coverage = None
        allow_ocr_gaps = False
        width = None
        selected_column = None
        prepared = []
        total_rows = matched = 0
        csv_row = 0
        total = Decimal(0)
        extreme = None
        citations = []
        for record in self.store.records(collection_id, kinds=['table_row', 'table']):
            if _table_id(record) != table_id:
                continue
            if coverage is None:
                allow_ocr_gaps = _native_rows(record)
                coverage = _coverage(status, record['file_id'], allow_ocr_gaps=allow_ocr_gaps)
                if not coverage['complete']:
                    raise ValueError('The source table is incomplete or its extraction coverage is uncertain')
            if record.get('generation') != status.get('generation'):
                raise ValueError('Table evidence generation does not match collection status')
            if record['kind'] == 'table_row':
                csv_row += 1
                if type(record['data'].get('row')) is not int or record['data']['row'] != csv_row:
                    raise ValueError('CSV rows are missing, duplicated, or out of order')
            citations.append({'evidence_id': record['id'], 'locator': record['locator']})
            for row in _rows(record):
                if width is None:
                    width = len(row)
                    header = row if header_mode == 'first_row' else None
                    if column is not None or operation != 'count':
                        selected_column = _column(column, header, width)
                    for item in filters:
                        index = _column(item['column'], header, width)
                        numeric = item['op'] not in {'eq', 'ne'} or not isinstance(item['value'], str)
                        value = _number(item['value']) if numeric else item['value']
                        prepared.append((index, item['op'], value, numeric))
                    if header_mode == 'first_row':
                        continue
                if len(row) != width:
                    raise ValueError('The table contains inconsistent row widths')
                total_rows += 1
                value = _number(row[selected_column]) if operation != 'count' else None
                matches = True
                for index, op, expected, numeric in prepared:
                    cell = _number(row[index]) if numeric else row[index]
                    comparison = {'eq': lambda: cell == expected, 'ne': lambda: cell != expected,
                                  'gt': lambda: cell > expected, 'gte': lambda: cell >= expected,
                                  'lt': lambda: cell < expected, 'lte': lambda: cell <= expected}[op]()
                    matches = comparison and matches
                if not matches:
                    continue
                matched += 1
                if operation in {'sum', 'mean'}:
                    total = _add(total, value)
                elif operation == 'min':
                    extreme = value if extreme is None or value < extreme else extreme
                elif operation == 'max':
                    extreme = value if extreme is None or value > extreme else extreme
        if coverage is None:
            raise ValueError('Unknown table_id or table has no extracted rows')
        final_status = self.store.status(collection_id)
        if _coverage(final_status, coverage['file_id'], allow_ocr_gaps=allow_ocr_gaps) != coverage:
            raise ValueError('Source coverage changed during calculation; retry the calculation')
        if operation in {'mean', 'min', 'max'} and not matched:
            raise ValueError('The operation is undefined when no data rows match')
        if operation == 'count':
            result = str(matched)
        elif operation == 'sum':
            result = format(total, 'f')
        elif operation == 'mean':
            with localcontext() as ctx:
                ctx.prec = max(28, len(total.as_tuple().digits))
                ctx.rounding = ROUND_HALF_EVEN
                result = format(total / Decimal(matched), 'f')
        else:
            result = format(extreme, 'f')
        return {'collection_id': collection_id, 'table_id': table_id, 'operation': operation,
                'column': column, 'result': result, 'filters': [dict(item) for item in filters],
                'total_data_rows': total_rows, 'matched_rows': matched, 'rows_used': matched,
                'citations': citations, 'header_assumption': assumption, 'header_mode': header_mode,
                'coverage': coverage,
                'mean_rounding': 'ROUND_HALF_EVEN, at least 28 significant digits' if operation == 'mean' else None}
