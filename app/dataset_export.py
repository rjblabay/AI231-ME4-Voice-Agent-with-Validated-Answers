"""Export actual executed tables, never model-authored replacement values."""
import csv,hashlib,io,json
from pathlib import Path


def export_result(result,directory,title):
    if result.get('partial') or result.get('missing') or not result.get('verified'):
        raise ValueError('The calculation has unresolved parts. Finish it before publishing a dataset.')
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    tables=[];seen=set()
    for output in result.get('outputs',[]):
        if output.get('action')!='table' or output.get('result',{}).get('status')=='error':continue
        data=output['result'];rows=data.get('all_rows',data.get('rows',[]))
        if not rows:continue
        if data.get('all_rows_truncated'):raise ValueError('The complete breakdown is too large for this export.')
        fingerprint=hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
        if fingerprint in seen:continue
        seen.add(fingerprint)
        if len(tables)>=10:raise ValueError('Export is limited to ten result tables.')
        columns=list(rows[0])
        if not columns or any(not isinstance(r,dict) or list(r)!=columns for r in rows):raise ValueError('The saved table has inconsistent columns.')
        buffer=io.StringIO(newline='');writer=csv.DictWriter(buffer,fieldnames=columns,lineterminator='\n')
        writer.writeheader();writer.writerows(rows)
        text=buffer.getvalue()
        if len(text.encode())>5_000_000:raise ValueError('A CSV export exceeds 5 MB.')
        name='data/'+title+('' if not tables else '-'+str(len(tables)+1))+'.csv'
        tables.append({'path':name,'content':text,'rows':len(rows),'columns':columns})
    if not tables:raise ValueError('No saved table rows are available to export.')
    sources=list(dict.fromkeys(v.get('source','') for v in result.get('inputs',{}).values() if v.get('source')))
    card='# '+title+'\n\nExported from executed ME4 calculation results.\n\n'
    card+='\n'.join('- '+t['path']+': '+str(t['rows'])+' rows' for t in tables)+'\n\n'
    card+='Sources:\n'+'\n'.join('- '+s for s in sources)+'\n\nSource revision: '+str(result.get('source_revision','recorded in the source task'))+'\n'
    tables.append({'path':'README.md','content':card})
    for file in tables:
        file['sha256']=hashlib.sha256(file['content'].encode()).hexdigest()
        path=directory/file['path'];path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(file['content'].encode())
        file['local_path']=str(path)
    return tables
