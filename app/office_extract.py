"""Native Office text/tables with sheet, row, formula and paragraph provenance."""
from datetime import date,datetime,timedelta
from decimal import Decimal
import posixpath,re,zipfile
from app.excel_formulas import Workbook,FormulaError,col_number,col_name

S={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
W={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}


def package(path):
    archive=zipfile.ZipFile(path)
    if len(archive.infolist())>10000 or sum(e.file_size for e in archive.infolist())>128_000_000:
        archive.close();raise ValueError('package_part_limit')
    if any(e.flag_bits&1 for e in archive.infolist()):archive.close();raise ValueError('encrypted_document')
    return archive


def native_table(rows,number,source_rows,**extra):
    return {'kind':'table','table':number,'rows':rows,'source_rows':source_rows,
            'method':'native_office',**extra}


def docx_units(req,assets,store):
    from app.document_extract import xml_part,base_unit
    store.state(req['import_id'],req['file_id'],'processing',1)
    if 1 in store.completed(req['import_id'],req['file_id']):return
    unit=base_unit(req);paragraph=0;table_number=0
    with package(req['path']) as archive:
        body=xml_part(archive,'word/document.xml').find('w:body',W)
        for child in body:
            if child.tag.endswith('}p'):
                paragraph+=1;text=''.join(t.text or '' for t in child.findall('.//w:t',W))
                if text.strip():unit['segments'].append({'kind':'text','text':text,'paragraph':paragraph})
            elif child.tag.endswith('}tbl'):
                table_number+=1
                rows=[[''.join(t.text or '' for t in c.findall('.//w:t',W)) for c in r.findall('w:tc',W)] for r in child.findall('w:tr',W)]
                if not rows:continue
                if sum(map(len,rows))>100000:raise ValueError('column_count_limit')
                width=max(map(len,rows));rows=[r+['']*(width-len(r)) for r in rows]
                unit['segments'].append(native_table(rows,table_number,list(range(1,len(rows)+1))))
                header=rows[0]
                for index,row in enumerate(rows[1:],2):
                    text='; '.join((header[i] or 'Column '+str(i+1))+': '+v for i,v in enumerate(row) if v)
                    unit['segments'].append({'kind':'text','text':text,'table':table_number,'row':index,'paragraph':paragraph})
    yield 1,unit


def xlsx_units(req,assets,store):
    from app.document_extract import xml_part,base_unit
    with package(req['path']) as archive:
        workbook=xml_part(archive,'xl/workbook.xml')
        relationships={r.attrib['Id']:r.attrib for r in xml_part(archive,'xl/_rels/workbook.xml.rels')}
        shared=[]
        if 'xl/sharedStrings.xml' in archive.namelist():
            shared=[''.join(t.text or '' for t in e.findall('.//s:t',S)) for e in xml_part(archive,'xl/sharedStrings.xml')]
        cells={};sheets=[];date_styles=set()
        if 'xl/styles.xml' in archive.namelist():
            styles=xml_part(archive,'xl/styles.xml');custom={int(e.attrib['numFmtId']):e.attrib.get('formatCode','') for e in styles.findall('s:numFmts/s:numFmt',S)}
            for i,node in enumerate(styles.findall('s:cellXfs/s:xf',S)):
                code=int(node.attrib.get('numFmtId',0))
                if code in set(range(14,23))|{45,46,47} or re.search(r'[yd]',custom.get(code,''),re.I):date_styles.add(i)
        for sheet in workbook.findall('s:sheets/s:sheet',S):
            title=sheet.attrib['name'];rid=sheet.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']
            relation=relationships[rid]
            if relation.get('TargetMode')=='External':raise ValueError('external_worksheet_rejected')
            target=relation['Target'];target=target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
            if not target.startswith('xl/worksheets/'):raise ValueError('invalid_worksheet_target')
            xml=xml_part(archive,target);data={}
            for cell in xml.findall('s:sheetData/s:row/s:c',S):
                ref=cell.attrib['r']
                if not re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]{0,5}',ref):raise ValueError('invalid_cell_reference')
                typ=cell.attrib.get('t','n');value=cell.findtext('s:v',namespaces=S)
                if typ=='inlineStr':value=''.join(t.text or '' for t in cell.findall('.//s:t',S))
                elif typ=='s':value=shared[int(value)] if value is not None else ''
                elif typ=='b':value=value=='1'
                elif typ=='n' and value not in (None,''):value=Decimal(value)
                formula=cell.find('s:f',S)
                data[ref]={'value':value,'style':int(cell.attrib.get('s',0))}
                if formula is not None:data[ref]['formula']=formula.text or 'UNSUPPORTED_SHARED_FORMULA()'
            cells[title]=data;sheets.append((title,xml))
        book=Workbook(cells);completed=store.completed(req['import_id'],req['file_id'])
        store.state(req['import_id'],req['file_id'],'processing',len(sheets))
        for index,(title,xml) in enumerate(sheets,1):
            if index in completed:continue
            unit=base_unit(req,sheet=title);values={};ledger=[];errors=[]
            for ref,cell in cells[title].items():
                origin='literal'
                try:
                    value=book.value(title,ref)
                    if cell.get('formula'):origin='calculated'
                except (FormulaError,ValueError) as exc:
                    value='UNAVAILABLE_FORMULA_RESULT';origin='unavailable';errors.append({'cell':ref,'reason':str(exc)[:120]})
                if cell['style'] in date_styles and isinstance(value,Decimal):
                    value=(datetime(1899,12,30)+timedelta(days=float(value))).isoformat().removesuffix('T00:00:00')
                rendered='' if value is None else ('TRUE' if value is True else 'FALSE' if value is False else str(value))
                values[ref]=rendered
                if cell.get('formula'):ledger.append({'cell':ref,'formula':cell['formula'],'value':rendered,'origin':origin})
            max_row=max([int(re.search(r'\d+',r)[0]) for r in values] or [0]);max_col=max([col_number(re.match(r'[A-Z]+',r)[0]) for r in values] or [0])
            if max_row*max_col>300000:raise ValueError('column_count_limit')
            grid={r:[values.get(col_name(c)+str(r),'') for c in range(1,max_col+1)] for r in range(1,max_row+1)}
            regions=[];current=[]
            for row_number,row in grid.items():
                if any(row):current.append(row_number)
                elif current:regions.append(current);current=[]
            if current:regions.append(current)
            number=0
            for region in regions:
                candidates=[]
                for r in region[:5]:
                    present=[(c,v) for c,v in enumerate(grid[r],1) if v]
                    if len(present)>=3 and all(isinstance(cells[title].get(col_name(c)+str(r),{}).get('value'),str) and not cells[title].get(col_name(c)+str(r),{}).get('formula') for c,v in present):
                        candidates.append((len(present),-r,r))
                if candidates:
                    start=max(candidates)[2];used=[r for r in region if r>=start]
                    width=max(i+1 for r in used for i,v in enumerate(grid[r]) if v)
                    rows=[grid[r][:width] for r in used]
                    if any(not c.strip() for c in rows[0]) or len(set(rows[0]))!=len(rows[0]):continue
                    number+=1;unit['segments'].append(native_table(rows,number,used,source_columns=[col_name(c) for c in range(1,width+1)]))
                else:
                    used=[r for r in region if len([v for v in grid[r] if v])>=2 and grid[r][0]]
                    if used:
                        width=max(i+1 for r in used for i,v in enumerate(grid[r]) if v)
                        rows=[['Field','Value']+['Extra '+str(c) for c in range(3,width+1)]]+[grid[r][:width] for r in used]
                        number+=1;unit['segments'].append(native_table(rows,number,[None]+used,source_columns=[col_name(c) for c in range(1,width+1)]))
            # Text rows are independent records; retrieval never has to infer
            # cell relationships from an arbitrary flattened worksheet window.
            for region in regions:
                header=grid[region[0]]
                for r in region:
                    fields=[]
                    for c,value in enumerate(grid[r]):
                        if not value or value=='UNAVAILABLE_FORMULA_RESULT':continue
                        label=header[c] if r!=region[0] and header[c] else col_name(c+1)
                        fields.append(label+': '+value)
                    if fields:unit['segments'].append({'kind':'text','text':f'Worksheet {title}, row {r}. '+'; '.join(fields),'row':r,'paragraph':r})
            unit['calculation']={'as_of':book.as_of.isoformat(),'engine':'bounded_excel_interpreter','formulae':ledger,'errors':errors,
                                 'policy':'Supported formulas recomputed; unsupported values remain unavailable; whole-column aggregates use the populated range.'}
            if errors:unit['gaps'].append('uncached_formula_cells')
            yield index,unit
