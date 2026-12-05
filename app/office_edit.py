"""Save a native Office edit as a new workspace file."""
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import tempfile
import zipfile

from app.import_pipeline import ROOT
from app.office_extract import package

REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
FORMATS = {'cell': '.xlsx', 'paragraph': '.docx', 'slide title': '.pptx', 'slide text': '.pptx'}


def parse_edit(text):
    # Match only explicit edits. The text after "to" is the user's replacement.
    start = r'^(?:(?:please|(?:can|could|would) you(?: please)?)\s+)?(?:set|change|update|replace)\s+(?:the\s+)?'
    file = r'(?:the\s+)?(?:imported\s+)?(?:workbook\s+|document\s+|presentation\s+)?(?P<file>[^/\\\n]+?)'
    patterns = [
        ('cell', r'cell\s+(?P<target>[a-z]{1,3}\s*[1-9]\d{0,6})\s+(?:on|in)\s+(?:sheet\s+)?(?P<sheet>.+?)\s+(?:of|in)\s+'),
        ('cell', r'cell\s+(?P<target>[a-z]{1,3}\s*[1-9]\d{0,6})\s+(?:on|in|of)\s+'),
        ('paragraph', r'paragraph\s+(?P<target>[1-9]\d*)\s+(?:of|in)\s+'),
        ('slide title', r'(?:title\s+(?:of|on)\s+slide\s+(?P<target>[1-9]\d*)|slide\s+(?P<number>[1-9]\d*)\s+title)\s+(?:of|in)\s+'),
        ('slide text', r'text\s+box\s+(?P<shape>.+?)\s+on\s+slide\s+(?P<target>[1-9]\d*)\s+(?:of|in)\s+'),
    ]
    for kind, pattern in patterns:
        m = re.fullmatch(start + pattern + file + r'\s+to\s+(?P<value>.+)', text.strip(), re.I)
        if m:
            fields = m.groupdict()
            return kind, fields['file'].strip(' "'), fields['target'] or fields.get('number'), fields.get('sheet') or fields.get('shape') or '', fields['value'].strip()
    return None


def source_file(name, ext, workspace, imports):
    def key(label):
        return re.sub(r'[^a-z0-9]', '', Path(label).stem.casefold())
    if not name or '/' in name or '\\' in name or (Path(name).suffix and Path(name).suffix.lower()!=ext):
        raise ValueError('Specify one Office filename.')
    matches = {}
    for path in workspace.iterdir():
        if path.suffix.lower()==ext and key(path.name)==key(name) and path.is_file() and not path.is_symlink():
            matches['workspace:'+path.name] = (path, path.name, None)
    for manifest in imports.glob('*/manifest.json'):
        data = json.loads(manifest.read_text())
        if not data.get('hash_verified'):
            continue
        for item in data['members']:
            label = Path(item['path']).name
            if label.startswith('._') or Path(label).suffix.lower()!=ext or key(label)!=key(name):
                continue
            path = (Path(data.get('storage_root',manifest.parent))/item['stored_path']).resolve()
            if path.is_file() and any(path.is_relative_to(root.resolve()) for root in (imports.parent,Path.home()/'.cache/huggingface/hub')):
                matches[item['sha256']] = (path,label,item['sha256'])
    if len(matches)!=1:
        raise ValueError('Specify one unique imported or workspace filename.')
    return next(iter(matches.values()))


def edit_copy(request, workspace, imports):
    from lxml import etree as xml
    kind,name,target,qualifier,value = request
    workspace.mkdir(parents=True,exist_ok=True)
    path,label,expected = source_file(name,FORMATS[kind],workspace,imports)
    if len(value)>4000 or path.stat().st_size>64_000_000:
        raise ValueError('This edit exceeds the document size limit.')
    if expected and hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
        raise ValueError('The imported source has changed.')
    with package(path) as archive, tempfile.TemporaryDirectory(dir=workspace) as tmp:
        def root(part):
            return xml.fromstring(archive.read(part),xml.XMLParser(resolve_entities=False,no_network=True))
        def related(part, element):
            rid=element.get('{%s}id'%REL)
            directory,base=posixpath.split(part)
            for link in root(f'{directory}/_rels/{base}.rels'):
                if link.get('Id')==rid and link.get('TargetMode')!='External':
                    dest=link.get('Target')
                    return posixpath.normpath(posixpath.join(directory,dest)).lstrip('/')
            raise ValueError('The requested Office part is missing.')
        def one(items):
            if len(items)!=1:raise ValueError('The requested target is missing or ambiguous.')
            return items[0]
        def replace_text(paragraph,ns):
            runs=paragraph.findall('.//{%s}t'%ns)
            if not runs:
                run=xml.SubElement(paragraph,'{%s}r'%ns)
                runs=[xml.SubElement(run,'{%s}t'%ns)]
            for run in runs:run.text=None
            runs[0].text=value
            runs[0].set('{http://www.w3.org/XML/1998/namespace}space','preserve')
        changes={}
        if kind=='cell':
            part='xl/workbook.xml';book=root(part)
            sheets=list(book.iter('{%s}sheet'%S))
            if not qualifier and len(sheets)>1:
                raise ValueError('Name the sheet. Available sheets include '+', '.join(e.get('name') for e in sheets[:6])+'.')
            sheet=one([e for e in sheets if not qualifier or re.sub(r'[^a-z0-9]','',e.get('name','').casefold())==re.sub(r'[^a-z0-9]','',qualifier.casefold())])
            part=related(part,sheet);tree=root(part)
            from app.excel_formulas import col_number
            addr=target.replace(' ','').upper()
            letters,num=re.fullmatch(r'([A-Z]+)(\d+)',addr).groups()
            col=col_number(letters);num=int(num)
            if num>1048576 or col>16384:raise ValueError('Cell address exceeds the worksheet limits.')
            def coordinates(address):
                match=re.fullmatch(r'([A-Z]+)([0-9]+)',address)
                return col_number(match[1]), int(match[2])
            for merged in tree.iter('{%s}mergeCell'%S):
                bounds=merged.get('ref','').split(':')
                if len(bounds)==2:
                    left,top=coordinates(bounds[0]);right,bottom=coordinates(bounds[1])
                    if left<=col<=right and top<=num<=bottom and addr!=bounds[0]:
                        raise ValueError('Select the top-left cell of the merged range.')
            dimension=tree.find('{%s}dimension'%S)
            if dimension is not None:
                corners=[coordinates(x) for x in dimension.get('ref','A1').split(':')]+[(col,num)]
                from app.excel_formulas import col_name
                dimension.set('ref',col_name(min(x for x,y in corners))+str(min(y for x,y in corners))+':'+col_name(max(x for x,y in corners))+str(max(y for x,y in corners)))
            sheetdata=one(tree.findall('{%s}sheetData'%S))
            def ordered(parent,tag,number,index,attrs):
                for node in parent.findall('{%s}%s'%(S,tag)):
                    n=index(node)
                    if n==number:return node
                    if n>number:
                        new=xml.Element('{%s}%s'%(S,tag),attrs);node.addprevious(new);return new
                return xml.SubElement(parent,'{%s}%s'%(S,tag),attrs)
            row=ordered(sheetdata,'row',num,lambda n:int(n.get('r')),{'r':str(num)})
            cell=ordered(row,'c',col,lambda n:col_number(re.match('[A-Z]+',n.get('r'))[0]),{'r':addr})
            if cell.find('{%s}f'%S) is not None:raise ValueError('This cell contains a formula. Choose an input cell.')
            for child in list(cell):
                if child.tag in ('{%s}v'%S,'{%s}is'%S):cell.remove(child)
            numeric=re.fullmatch(r'-?(?:0|[1-9]\d*)(?:\.\d+)?',value.removesuffix('.'))
            if numeric:
                cell.set('t','n');xml.SubElement(cell,'{%s}v'%S).text=numeric[0]
            else:
                cell.set('t','inlineStr');t=xml.SubElement(xml.SubElement(cell,'{%s}is'%S),'{%s}t'%S);t.text=value
                t.set('{http://www.w3.org/XML/1998/namespace}space','preserve')
            calc=book.find('{%s}calcPr'%S)
            if calc is not None:
                calc.set('fullCalcOnLoad','1');changes['xl/workbook.xml']=book
        elif kind=='paragraph':
            part='word/document.xml';tree=root(part)
            paragraphs=tree.findall('{%s}body/{%s}p'%(W,W))
            if not 1<=int(target)<=len(paragraphs):raise ValueError('Paragraph number is outside the document.')
            replace_text(paragraphs[int(target)-1],W)
        else:
            part='ppt/presentation.xml';slides=root(part).findall('{%s}sldIdLst/{%s}sldId'%(P,P))
            if not 1<=int(target)<=len(slides):raise ValueError('Slide number is outside the presentation.')
            part=related(part,slides[int(target)-1]);tree=root(part)
            shapes=[]
            for shape in tree.iter('{%s}sp'%P):
                ph=shape.find('.//{%s}ph'%P);prop=shape.find('.//{%s}cNvPr'%P)
                if ((kind=='slide title' and ph is not None and ph.get('type') in ('title','ctrTitle')) or
                    (kind=='slide text' and prop is not None and prop.get('name','').casefold()==qualifier.strip(' "').casefold())):
                    shapes.append(shape)
            body=one(shapes).find('{%s}txBody'%P)
            if body is None:raise ValueError('The selected shape has no editable text.')
            paragraphs=body.findall('{%s}p'%A)
            replace_text(paragraphs[0],A)
            for paragraph in paragraphs[1:]:body.remove(paragraph)
        changes[part]=tree
        out=Path(tmp)/'edited'
        with zipfile.ZipFile(out,'w') as edited:
            for info in archive.infolist():
                content=xml.tostring(changes[info.filename],encoding='UTF-8',xml_declaration=True) if info.filename in changes else archive.read(info)
                edited.writestr(info,content)
        with package(out) as check:
            if check.testzip():raise ValueError('The edited file failed verification.')
        for n in range(1,1001):
            suffix='-edited' if n==1 else f'-edited-{n}'
            dest=workspace/(Path(label).stem+suffix+FORMATS[kind])
            try:os.link(out,dest)
            except FileExistsError:continue
            return dest.name
        raise ValueError('The workspace contains too many edited copies.')


def voice_edit(request):
    try:
        saved=edit_copy(request,Path(os.environ.get('ME3_FILE_WORKSPACE',ROOT/'data/onit/data')),ROOT/'data/imports')
        return 'Saved the edited copy as '+saved+' in the workspace.'
    except ValueError as exc:
        return 'Could not save the edit. '+str(exc)
    except Exception:
        return 'Could not save this Office document. Check the file format and target.'



def voice_upload(text):
    match=re.fullmatch(r"(?:please )?(?:upload|publish) (.+?) to (?:a |a new |new )?public github repo(?:sitory)? (?:named |called )?(.+?)[.!?]*",text.strip(),re.I)
    if not match:
        return None
    name=re.sub(r'\s+dot\s+', '.',match[1],flags=re.I)
    name=re.sub(r'[. ]+(x\s*l\s*s\s*x|d\s*o\s*c\s*x|p\s*p\s*t\s*x)[.!?]*$',lambda m:'.'+re.sub(r'\s+','',m[1]).lower(),name,flags=re.I)
    suffix=Path(name).suffix.lower()
    if suffix not in FORMATS.values():
        return 'Say the saved filename and extension, such as Demo Sheet edited dot xlsx.'
    workspace=Path(os.environ.get('ME3_FILE_WORKSPACE',ROOT/'data/onit/data'))
    try:
        source,label,_=source_file(name,suffix,workspace,workspace/'no-imports')
        from app.remote_repositories import prepare_repository_change,accept_repository_change
        repo=re.sub(r'[^a-z0-9]+','-',match[2].casefold()).strip('-')
        proposal=prepare_repository_change('github','publish',repo,{'private':False,'path':label,'source_path':label})
        accept_repository_change(proposal,text)
        return 'Queued '+label+' for upload to public GitHub repository '+repo+'.'
    except Exception:
        return 'Could not queue this upload. Check the saved filename and GitHub connection.'
