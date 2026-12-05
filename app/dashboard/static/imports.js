const ui = id => document.getElementById(id);
const chunkSize = 2 * 1024 * 1024;
let paused = false, controller = null, active = null;
async function api(path, options={}) {
  const response = await fetch(path,{...options,headers:{'X-ME3-Dashboard':'1',...(options.headers||{})}});
  const body = await response.json(); if(!response.ok) throw new Error(body.detail||'Request failed');return body;
}
async function hashFile(file) {
  const hash = new IncrementalSHA256();
  for(let offset=0;offset<file.size;offset+=chunkSize) {
    if(paused) throw new Error('Transfer paused. Start again to resume.');
    hash.update(new Uint8Array(await file.slice(offset,offset+chunkSize).arrayBuffer()));
    ui('upload-status').textContent=`Hashing source: ${Math.min(offset+chunkSize,file.size).toLocaleString()} / ${file.size.toLocaleString()} bytes`;
    await new Promise(resolve=>setTimeout(resolve,0));
  }
  return hash.hex();
}
ui('pause-upload').addEventListener('click',()=>{paused=true;controller?.abort();});
ui('upload-form').addEventListener('submit',async event=>{
  event.preventDefault();const file=ui('upload-file').files[0];if(!file)return;
  paused=false;ui('start-upload').disabled=true;ui('pause-upload').disabled=false;
  try {
    const sha256=await hashFile(file);
    let state=await api('/api/imports',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:file.name,size:file.size,sha256})});
    active=state.id;
    if(state.state==='hash_mismatch') state=await api(`/api/imports/${active}/reset`,{method:'POST'});
    let offset=state.received;
    while(offset<file.size) {
      if(paused)throw new Error('Transfer paused. Start again to resume.');
      controller=new AbortController();
      state=await api(`/api/imports/${active}/chunks?offset=${offset}`,{method:'PUT',body:file.slice(offset,offset+chunkSize),signal:controller.signal});
      offset=state.received;ui('upload-progress').value=offset/Math.max(1,file.size);
      ui('upload-status').textContent=`Saved on Pi: ${offset.toLocaleString()} / ${file.size.toLocaleString()} bytes`;
    }
    await api(`/api/imports/${active}/complete`,{method:'POST'});
    ui('upload-status').textContent='Transfer complete. Background verification/extraction queued. You can keep talking to ME4.';
  } catch(error) {
    ui('upload-status').textContent=paused?'Paused. Start again or reselect the same file after reconnecting.':`${error.message}. Saved chunks remain; retry to resume.`;
  } finally {controller=null;ui('start-upload').disabled=false;ui('pause-upload').disabled=true;refreshImports();}
});
async function refreshImports() {
  try {
    const data=await api('/api/imports');const list=ui('import-list');list.replaceChildren();
    for(const item of data.imports) {
      const button=document.createElement('button');button.type='button';button.style.display='block';
      button.textContent=`${item.name}: ${item.state}, ${item.received.toLocaleString()} / ${item.size.toLocaleString()} bytes`;
      button.addEventListener('click',()=>{active=item.id;refreshImports();});list.append(button);
    }
    if(active) {
      const item=await api(`/api/imports/${active}`);
      ui('import-details').textContent=JSON.stringify(item,null,2);
      if(item.extraction) {
        const e=item.extraction;
        const index=item.collection;
        const readiness=index?`${index.indexed_units} / ${index.total_units||'?'} units indexed (${index.status}).`:'Index pending.';
        ui('upload-status').textContent=`Document processing: ${e.task_state||'processing'}; ${e.completed_units} / ${e.total_units||'?'} units saved; ${e.gap_count} coverage gaps. ${readiness}`;
      }
      else if(item.task_state==='failed')ui('upload-status').textContent=`Preparation failed: ${item.error}. The original upload is retained.`;
      else if(item.task_state==='completed')ui('upload-status').textContent=`${item.name}: ${item.state}. Hash verified. Indexing has not run.`;
      else if(item.task_state)ui('upload-status').textContent=`Background task: ${item.task_state}; ${item.task_stage||'waiting for worker'}.`;
    }
  }catch{ /* Keep existing status during a disconnect; the next refresh retries. */ }
}
refreshImports();setInterval(refreshImports,2500);
ui('extract-now').addEventListener('click',async()=>{
  if(!active)return;
  try{await api(`/api/imports/${active}/extraction`,{method:'POST'});await refreshImports();}
  catch(error){ui('upload-status').textContent=error.message;}
});
for(const action of ['pause','resume','cancel'])ui(`extract-${action}`).addEventListener('click',async()=>{
  if(!active)return;
  try{await api(`/api/imports/${active}/extraction/control`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})});await refreshImports();}
  catch(error){ui('upload-status').textContent=error.message;}
});
