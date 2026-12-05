"""Local parsers/OCR, executed in a bounded child process; no imported code runs."""
from __future__ import annotations
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import resource
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

from app.document_pipeline import Documents, child_limits, parent_death
from app.import_pipeline import ROOT

NS = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
      'c': 'http://schemas.openxmlformats.org/drawingml/2006/chart',
      'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}


def ocr_config():
    prefix = ROOT / 'data/tools/ocr/runtime'
    binary = os.environ.get('ME4_OCR_BINARY') or shutil.which('tesseract')
    if not binary and (prefix / 'usr/bin/tesseract').exists(): binary = str(prefix / 'usr/bin/tesseract')
    env = {**os.environ, 'OMP_THREAD_LIMIT': '1'}
    args = []
    data = prefix / 'usr/share/tesseract-ocr/5/tessdata'
    if data.exists(): args = ['--tessdata-dir', str(data)]
    libraries = prefix / 'usr/lib/aarch64-linux-gnu'
    if libraries.exists(): env['LD_LIBRARY_PATH'] = str(libraries) + ':' + env.get('LD_LIBRARY_PATH', '')
    return binary, args, env


def ocr_image(path, seconds=20):
    binary, options, env = ocr_config()
    if not binary: return {'text': '', 'confidence': None, 'words': [], 'gap': 'ocr_unavailable'}
    try:
        result = subprocess.run([binary, *options, str(path), 'stdout', '-l', 'eng', '--psm', '3', 'tsv'],
                                env=env, capture_output=True, text=True, timeout=seconds,
                                preexec_fn=parent_death(os.getpid()) if sys.platform.startswith('linux') else None)
    except subprocess.TimeoutExpired:
        return {'text': '', 'confidence': None, 'words': [], 'gap': 'ocr_timeout'}
    if result.returncode: return {'text': '', 'confidence': None, 'words': [], 'gap': 'ocr_error'}
    words = []
    for row in csv.DictReader(io.StringIO(result.stdout), delimiter='\t'):
        try:
            confidence = float(row['conf'])
            if not 0 <= confidence <= 100 or not row['text'].strip(): continue
            words.append({'text': row['text'], 'confidence': confidence,
                          'bbox': [int(row[k]) for k in ('left', 'top', 'width', 'height')]})
        except (ValueError, KeyError): continue
    score = sum(w['confidence'] for w in words)/len(words) if words else None
    return {'text': ' '.join(w['text'] for w in words), 'confidence': score, 'words': words,
            'confidence_method': 'tesseract_mean_word_score_not_probability',
            'gap': ('ocr_no_text' if not words else 'ocr_low_confidence' if score < 60 else None)}


def asset_bytes(folder, data, extension):
    sha = hashlib.sha256(data).hexdigest()
    path = folder / (sha + '.' + extension)
    if not path.exists():
        temp = path.with_suffix(path.suffix + '.tmp')
        temp.write_bytes(data); temp.replace(path)
    return path


def ocr_cached(path, seconds):
    cache = path.with_suffix(path.suffix + '.ocr.json')
    if cache.exists():
        value = json.loads(cache.read_text())
        if value.get('gap') not in ('ocr_unavailable', 'ocr_timeout', 'ocr_error'): return value
    value = ocr_image(path, seconds)
    temporary = cache.with_suffix('.tmp'); temporary.write_text(json.dumps(value)); temporary.replace(cache)
    return value


def base_unit(req, **locator):
    return {'locator': {'source_path': req['source_path'], 'source_sha256': req['sha256'],
                        'archive_chain': req['archive_chain'], **locator},
            'segments': [], 'assets': [], 'gaps': []}


def pdf_units(req, assets, store):
    import pymupdf
    with pymupdf.open(req['path']) as doc:
        if doc.needs_pass: raise ValueError('encrypted_document')
        store.state(req['import_id'], req['file_id'], 'processing', len(doc))
        completed = store.completed(req['import_id'], req['file_id'])
        for number in range(len(doc)):
            if number+1 in completed: continue
            unit = base_unit(req, page=number+1, coordinate_space='pdf_points')
            try:
                page = doc[number]
                line = 1
                for block in page.get_text('blocks', sort=True):
                    if len(block) > 6 and block[6] != 0: continue
                    text = block[4]
                    if not text.strip(): continue
                    count = max(1, len(text.splitlines()))
                    unit['segments'].append({'kind': 'text', 'text': text, 'bbox': list(block[:4]),
                                             'line_start': line, 'line_end': line+count-1, 'method': 'native'})
                    line += count
                native_chars = sum(len(s['text'].strip()) for s in unit['segments'])
                if native_chars < 40:
                    pixmap = page.get_pixmap(dpi=150, alpha=False)
                    if pixmap.width*pixmap.height > 16_000_000: raise ValueError('page_pixel_limit')
                    image = asset_bytes(assets, pixmap.tobytes('png'), 'png')
                    result = ocr_cached(image, req['ocr_seconds'])
                    unit['segments'].append({'kind': 'ocr_text', **result, 'asset': str(image),
                                             'coordinate_space': 'image_pixels', 'dpi': 150})
                    if result['gap']: unit['gaps'].append(result['gap'])
                    unit['assets'].append({'path': str(image), 'type': 'page_render', 'page': number+1})
                images = page.get_images(full=True)
                seen = set()
                candidates = [image for image in images if image[2] >= 250 and image[3] >= 100]
                for image in candidates[:req['max_figures_per_page']]:
                    xref = image[0]
                    if xref in seen: continue
                    seen.add(xref)
                    rectangles = [list(r) for r in page.get_image_rects(xref)]
                    if image[2]*image[3] > 12_000_000:
                        unit['gaps'].append('figure_pixel_limit'); continue
                    pixmap = pymupdf.Pixmap(doc, xref)
                    if pixmap.n > 4: pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
                    path = asset_bytes(assets, pixmap.tobytes('png'), 'png')
                    result = ocr_cached(path, req['ocr_seconds'])
                    unit['assets'].append({'path': str(path), 'type': 'embedded_image', 'bbox': rectangles,
                                           'ocr': result, 'visual_interpretation': 'not_performed'})
                    unit['gaps'].append('figure_semantics_not_interpreted')
                    if result['gap']: unit['gaps'].append(result['gap'])
                if len(candidates) > req['max_figures_per_page']: unit['gaps'].append('figure_count_limit')
                drawings = page.get_drawings()
                from app.org_chart_graph import segment_for
                chart=segment_for(page)
                if chart:unit['segments'].append(chart)
                if 0 < len(drawings) < 1500:
                    try:
                        # Geometry only: the installed 2.1 default invokes a layout
                        # model, which exceeds the bounded parser's memory budget.
                        finder = page.find_tables(use_layout=False)
                        if finder is None: raise RuntimeError('table_detector_failed')
                        tables = finder.tables
                        for index, table in enumerate(tables):
                            rows = table.extract()
                            if sum(len(row) for row in rows) > 20000:
                                unit['gaps'].append('table_cell_limit'); continue
                            unit['segments'].append({'kind': 'table', 'table': index+1, 'bbox': list(table.bbox),
                                                     'rows': rows, 'method': 'native_geometry', 'confidence': None})
                    except Exception as exc:
                        unit['gaps'].append('table_detection_error')
                        unit['table_error_type'] = type(exc).__name__
                        unit['table_error'] = str(exc)[:240]
                if len(drawings) > 20:
                    preview = asset_bytes(assets, page.get_pixmap(dpi=72, alpha=False).tobytes('png'), 'png')
                    unit['assets'].append({'path': str(preview), 'type': 'vector_page_preview', 'page': number+1})
                    unit['gaps'].append('vector_visuals_not_interpreted')
            except Exception as exc:
                unit['gaps'].append('unit_error')
                unit['error_type'] = type(exc).__name__
            yield number+1, unit
        return len(doc)


def bounded_lines(stream):
    while True:
        line = stream.readline(1_048_577)
        if not line: return
        if len(line) > 1_048_576: raise ValueError('line_size_limit')
        yield line


def text_units(req, assets, store):
    completed = store.completed(req['import_id'], req['file_id'])
    with Path(req['path']).open(encoding='utf-8-sig', newline='') as stream:
        unit = base_unit(req)
        number, size, total = 0, 0, 0
        for line, text in enumerate(bounded_lines(stream), 1):
            unit['segments'].append({'kind': 'text', 'text': text, 'line_start': line, 'line_end': line})
            size += len(text)
            if len(unit['segments']) >= 500 or size >= 512_000:
                number += 1
                if number not in completed: yield number, unit
                unit = base_unit(req); size = 0
        if unit['segments']:
            number += 1
            if number not in completed: yield number, unit
        store.state(req['import_id'], req['file_id'], 'processing', number)


def csv_units(req, assets, store):
    completed = store.completed(req['import_id'], req['file_id'])
    csv.field_size_limit(1_048_576)
    with Path(req['path']).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(bounded_lines(stream))
        unit, number, previous, size = base_unit(req, table=1), 0, 0, 0
        for row_number, row in enumerate(reader, 1):
            if len(row) > 10000: raise ValueError('column_count_limit')
            unit['segments'].append({'kind': 'table_row', 'row': row_number, 'cells': row,
                                     'line_start': previous+1, 'line_end': reader.line_num,
                                     'columns': list(range(1,len(row)+1))})
            previous = reader.line_num; size += sum(map(len, row))
            if len(unit['segments']) >= 200 or size >= 512_000:
                number += 1
                if number not in completed: yield number, unit
                unit = base_unit(req, table=1); size = 0
        if unit['segments']:
            number += 1
            if number not in completed: yield number, unit
        store.state(req['import_id'], req['file_id'], 'processing', number)


def xml_part(archive, path):
    entry = archive.getinfo(path)
    if entry.file_size > 20_000_000: raise ValueError('xml_part_size_limit')
    data = archive.read(entry)
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper(): raise ValueError('xml_entities_rejected')
    return ET.fromstring(data)


def pptx_units(req, assets, store):
    completed = store.completed(req['import_id'], req['file_id'])
    with zipfile.ZipFile(req['path']) as archive:
        import re
        if len(archive.infolist()) > 10000: raise ValueError('package_part_limit')
        slides = sorted([p for p in archive.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml', p)],
                        key=lambda p: int(re.search(r'(\d+)\.xml', p)[1]))
        store.state(req['import_id'], req['file_id'], 'processing', len(slides))
        for index, name in enumerate(slides, 1):
            if index in completed: continue
            unit = base_unit(req, slide=index)
            root = xml_part(archive, name)
            for paragraph, node in enumerate(root.findall('.//a:p', NS), 1):
                text = ''.join(n.text or '' for n in node.findall('.//a:t', NS))
                if text: unit['segments'].append({'kind': 'text', 'text': text, 'paragraph': paragraph})
            for table, node in enumerate(root.findall('.//a:tbl', NS), 1):
                rows = []
                for row in node.findall('a:tr', NS):
                    rows.append([''.join(t.text or '' for t in cell.findall('.//a:t', NS)) for cell in row.findall('a:tc', NS)])
                unit['segments'].append({'kind': 'table', 'table': table, 'rows': rows, 'method': 'native_xml'})
            relpath = 'ppt/slides/_rels/' + Path(name).name + '.rels'
            if relpath in archive.namelist():
                for relation in xml_part(archive, relpath):
                    if relation.attrib.get('TargetMode') == 'External':
                        unit['gaps'].append('external_slide_asset_not_fetched'); continue
                    target = posixpath.normpath(posixpath.join('ppt/slides', relation.attrib.get('Target','')))
                    if target.startswith('ppt/media/') and target in archive.namelist():
                        part = archive.getinfo(target)
                        if part.file_size > 12_000_000:
                            unit['gaps'].append('figure_size_limit'); continue
                        extension = Path(target).suffix.lower().lstrip('.')
                        path = asset_bytes(assets, archive.read(part), extension)
                        result = ocr_cached(path, req['ocr_seconds']) if extension in ('png','jpg','jpeg','tiff','bmp') else None
                        unit['assets'].append({'path': str(path), 'type': 'slide_image', 'ocr': result,
                                               'visual_interpretation': 'not_performed'})
                        unit['gaps'].append('figure_semantics_not_interpreted')
                        if result and result['gap']: unit['gaps'].append(result['gap'])
                    elif target.startswith('ppt/charts/') and target in archive.namelist():
                        chart = xml_part(archive, target)
                        series = []
                        for node in chart.findall('.//c:ser', NS):
                            def points(tag):
                                return [{'index': p.attrib.get('idx'), 'value': p.findtext('c:v', namespaces=NS)}
                                        for p in node.findall('c:'+tag+'//c:pt', NS)]
                            series.append({'name': node.findtext('c:tx/c:v', namespaces=NS),
                                           'categories': points('cat'), 'values': points('val'),
                                           'x_values': points('xVal'), 'y_values': points('yVal')})
                        unit['segments'].append({'kind': 'chart_data', 'part': target, 'series': series,
                                                 'method': 'native_chart_cache'})
                        if not series: unit['gaps'].append('uncached_chart_data')
            yield index, unit


def image_units(req, assets, store):
    store.state(req['import_id'], req['file_id'], 'processing', 1)
    if 1 in store.completed(req['import_id'], req['file_id']): return
    unit = base_unit(req, image=1, coordinate_space='image_pixels')
    path = Path(req['path'])
    result = ocr_image(path, req['ocr_seconds'])
    unit['segments'].append({'kind': 'ocr_text', **result})
    unit['assets'].append({'path': str(path), 'type': 'source_image', 'visual_interpretation': 'not_performed'})
    if result['gap']: unit['gaps'].append(result['gap'])
    unit['gaps'].append('image_semantics_not_interpreted')
    yield 1, unit


def extract(req):
    from app.office_extract import xlsx_units,docx_units
    store = Documents(req['output_root'])
    assets = store.root / req['import_id'] / 'assets' / req['file_id']
    assets.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    handlers = {'txt': text_units, 'md': text_units, 'markdown': text_units, 'rst': text_units,
                'csv': csv_units, 'pdf': pdf_units, 'pptx': pptx_units,'xlsx':xlsx_units,'docx':docx_units,
                'png': image_units, 'jpg': image_units, 'jpeg': image_units, 'tiff': image_units}
    if req['kind'] not in handlers:
        store.state(req['import_id'], req['file_id'], 'unsupported', 0, 'unsupported_format'); return
    store.state(req['import_id'], req['file_id'], 'processing')
    try:
        for number, unit in handlers[req['kind']](req, assets, store):
            store.save(req['import_id'], req['file_id'], number, unit)
        with store.db() as db:
            row = db.execute('SELECT total_units FROM files WHERE import_id=? AND file_id=?', (req['import_id'],req['file_id'])).fetchone()
        total = row[0]
        metrics = {'wall_seconds': time.monotonic()-started, 'peak_rss_kb': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                   'cpu_affinity': sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None,
                   'native_confidence': None}
        store.finish(req['import_id'], req['file_id'], total or 0, metrics)
    except Exception as exc:
        allowed = {'encrypted_document','page_pixel_limit','xml_entities_rejected','column_count_limit',
                   'line_size_limit','xml_part_size_limit','package_part_limit'}
        error = str(exc) if type(exc) is ValueError and str(exc) in allowed else type(exc).__name__
        store.state(req['import_id'], req['file_id'], 'partial', error=error)


if __name__ == '__main__':
    expected_parent = int(os.environ.get('ME4_PARSER_PARENT', os.getppid()))
    child_limits(expected_parent)()
    extract(json.loads(Path(sys.argv[1]).read_text()))
