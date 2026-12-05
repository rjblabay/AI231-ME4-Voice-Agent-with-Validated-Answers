import hashlib,json,tempfile,unittest,zipfile
from pathlib import Path
from app.document_extract import extract
from app.document_pipeline import Documents


class NativeOfficeTests(unittest.TestCase):
    def test_xlsx_preserves_sheet_cells_and_calculates_supported_formula(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);path=root/'stock.xlsx'
            with zipfile.ZipFile(path,'w') as z:
                z.writestr('xl/workbook.xml','<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Stock" sheetId="1" r:id="r1"/></sheets></workbook>')
                z.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
                z.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Qty</t></is></c><c r="B1" t="inlineStr"><is><t>Price</t></is></c><c r="C1" t="inlineStr"><is><t>Value</t></is></c></row><row r="2"><c r="A2"><v>3</v></c><c r="B2"><v>3.50</v></c><c r="C2"><f>A2*B2</f><v/></c></row></sheetData></worksheet>')
            docs=Documents(root/'docs');sha=hashlib.sha256(path.read_bytes()).hexdigest();docs.register('a','f','stock.xlsx',sha,'xlsx')
            extract({'path':str(path),'kind':'xlsx','import_id':'a','file_id':'f','sha256':sha,'source_path':'stock.xlsx','archive_chain':[],'output_root':str(docs.root)})
            with docs.db() as db:rows=db.execute('SELECT data FROM units').fetchall()
            self.assertEqual(len(rows),1)
            unit=json.loads(rows[0][0]);self.assertEqual(unit['locator']['sheet'],'Stock')
            table=next(s for s in unit['segments'] if s['kind']=='table')
            self.assertEqual(table['rows'][1],['3','3.50','10.50'])
            self.assertEqual(table['source_rows'],[1,2])
            self.assertEqual(unit['calculation']['formulae'][0]['cell'],'C2')

    def test_docx_keeps_table_relationships_and_original_name(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);path=root/'directory.docx'
            with zipfile.ZipFile(path,'w') as z:z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Branch</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Manager</w:t></w:r></w:p></w:tc></w:tr><w:tr><w:tc><w:p><w:r><w:t>North</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Alex</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
            docs=Documents(root/'docs');sha=hashlib.sha256(path.read_bytes()).hexdigest();docs.register('a','f',path.name,sha,'docx')
            extract({'path':str(path),'kind':'docx','import_id':'a','file_id':'f','sha256':sha,'source_path':path.name,'archive_chain':[],'output_root':str(docs.root)})
            with docs.db() as db:row=db.execute('SELECT data FROM units').fetchone()
            self.assertIsNotNone(row)
            unit=json.loads(row[0]);self.assertEqual(unit['locator']['source_path'],'directory.docx')
            self.assertTrue(any(s['kind']=='table' and s['rows'][1]==['North','Alex'] for s in unit['segments']))
