import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from app.document_pipeline import Documents
from app.document_extract import extract, ocr_image


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Documents(self.root / 'output')

    def request(self, path, kind):
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        file_id = sha[:24]
        self.store.register('test', file_id, 'outer.zip/' + path.name, sha, kind)
        return {'import_id':'test','file_id':file_id,'path':str(path),'kind':kind,'source_path':'outer.zip/'+path.name,
                'sha256':sha,'archive_chain':['outer.zip'],'output_root':str(self.store.root),
                'max_figures_per_page':2,'ocr_seconds':20}

    def units(self, request):
        with self.store.db() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT data FROM units WHERE import_id=? AND file_id=? ORDER BY unit',
                                                        ('test',request['file_id']))]

    def test_text_line_and_archive_locations_and_restart_idempotence(self):
        path=self.root/'notes.md';path.write_text('First line\nSecond line\n')
        request=self.request(path,'md');extract(request);extract(request)
        units=self.units(request)
        self.assertEqual(len(units),1)
        self.assertEqual(units[0]['locator']['archive_chain'],['outer.zip'])
        self.assertEqual(units[0]['segments'][1]['line_start'],2)
        self.assertEqual(units[0]['segments'][1]['text'],'Second line\n')

    def test_csv_keeps_all_cells_and_physical_multiline_locations(self):
        path=self.root/'table.csv';path.write_text('name,value\n"two\nlines",42\n')
        request=self.request(path,'csv');extract(request)
        row=self.units(request)[0]['segments'][1]
        self.assertEqual(row['cells'],['two\nlines','42'])
        self.assertEqual((row['row'],row['line_start'],row['line_end']),(2,2,3))
        self.assertEqual(row['columns'],[1,2])

    def test_pptx_preserves_slide_paragraph_and_table_locations(self):
        path=self.root/'slides.pptx'
        xml='''<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>Slide evidence</a:t></a:r></a:p><a:tbl><a:tr><a:tc><a:p><a:r><a:t>Cell 1</a:t></a:r></a:p></a:tc></a:tr></a:tbl></p:sld>'''
        with zipfile.ZipFile(path,'w') as z:z.writestr('ppt/slides/slide1.xml',xml)
        request=self.request(path,'pptx');extract(request)
        unit=self.units(request)[0]
        self.assertEqual(unit['locator']['slide'],1)
        self.assertEqual(next(s for s in unit['segments'] if s['kind']=='table')['rows'],[['Cell 1']])

    def test_native_and_scanned_pdf_automatic_ocr(self):
        import pymupdf
        path=self.root/'mixed.pdf'
        text_image=pymupdf.open();page=text_image.new_page(width=500,height=200)
        page.insert_text((35,85),'SCANNED LEARNING RATE 0.01',fontsize=22)
        image=page.get_pixmap(dpi=150,alpha=False).tobytes('png')
        doc=pymupdf.open();page=doc.new_page();page.insert_text((40,80),'Native evidence on page one.')
        page=doc.new_page(width=500,height=200);page.insert_image(page.rect,stream=image)
        doc.save(path);doc.close();text_image.close()
        request=self.request(path,'pdf');extract(request)
        units=self.units(request)
        self.assertEqual([u['locator']['page'] for u in units],[1,2])
        self.assertIn('Native evidence',units[0]['segments'][0]['text'])
        ocr=next(s for s in units[1]['segments'] if s['kind']=='ocr_text')
        self.assertIn('LEARNING',ocr['text'])
        self.assertIsNotNone(ocr['confidence'])
        self.assertEqual(ocr['coordinate_space'],'image_pixels')

    def test_ocr_unavailable_is_explicit(self):
        with patch('app.document_extract.ocr_config',return_value=(None,[],{})):
            result=ocr_image(self.root/'missing.png')
        self.assertEqual(result['gap'],'ocr_unavailable')
        self.assertIsNone(result['confidence'])

    def test_native_pdf_table_rows_and_geometry(self):
        import pymupdf
        path=self.root/'table.pdf'
        doc=pymupdf.open();page=doc.new_page()
        for x in (40,160,280): page.draw_line((x,40),(x,120))
        for y in (40,80,120): page.draw_line((40,y),(280,y))
        for x,y,text in ((50,65,'Name'),(170,65,'Value'),(50,105,'Alpha'),(170,105,'42')):
            page.insert_text((x,y),text)
        doc.save(path);doc.close()
        request=self.request(path,'pdf');extract(request)
        table=next(s for s in self.units(request)[0]['segments'] if s['kind']=='table')
        self.assertEqual(table['rows'],[['Name','Value'],['Alpha','42']])
        self.assertEqual(table['bbox'],[40,40,280,120])

    def test_unsupported_format_and_xml_entities_are_not_silent_success(self):
        path=self.root/'data.bin';path.write_bytes(b'unsupported')
        extract(self.request(path,'bin'))
        self.assertEqual(self.store.summary('test')['files'][0]['state'],'unsupported')
        path=self.root/'bad.pptx'
        with zipfile.ZipFile(path,'w') as z:z.writestr('ppt/slides/slide1.xml','<!DOCTYPE a [<!ENTITY x "x">]><a/>')
        request=self.request(path,'pptx');extract(request)
        row=next(f for f in self.store.summary('test')['files'] if f['file_id']==request['file_id'])
        self.assertEqual(row['error'],'xml_entities_rejected')
