// Image regions are selected in normalized coordinates so they match the preview.
function cimeRegionRect(a,b) {
  const clamp=n=>Math.max(0,Math.min(1,Number(n)||0));
  const ax=clamp(a.x),ay=clamp(a.y),bx=clamp(b.x),by=clamp(b.y);
  return {x:Math.min(ax,bx),y:Math.min(ay,by),w:Math.abs(bx-ax),h:Math.abs(by-ay)};
}
function cimeRegionGrid(kind) {
  const cols=kind==='rows'?1:2,rows=kind==='cols'?1:2,out=[];
  for(let y=0;y<rows;y++)for(let x=0;x<cols;x++)
    out.push({x:x/cols,y:y/rows,w:1/cols,h:1/rows});
  return out;
}
function cimeRegionResults(data) {
  const rows=Array.isArray(data?.results)&&data.results.length?data.results:
    data?.identity_verified&&data?.canonical_title?[{title:data.canonical_title,cover:data.cover||''}]:[];
  const seen=new Set();
  return rows.filter(item=>{
    const key=String(item?.title||item?.title_english||'').trim().toLocaleLowerCase();
    if(!key||seen.has(key))return false;
    seen.add(key);return true;
  }).slice(0,5);
}
if(typeof module!=='undefined'&&module.exports)module.exports={cimeRegionRect,cimeRegionGrid,cimeRegionResults};

if(typeof window!=='undefined'&&typeof document!=='undefined'){
  (()=>{
  let bitmap=null,regions=[],drag=null,generation=0,controller=null,running=false;
  const el=id=>document.getElementById(id);
  function close(){
    generation++;controller?.abort();controller=null;running=false;drag=null;
    bitmap?.close?.();bitmap=null;regions=[];
    const panel=el('cimeRegionPanel');if(panel)panel.hidden=true;
    const preview=el('preview');if(preview?.getAttribute('src'))preview.style.display='block';
  }
  function draw(rebuild=true){
    const canvas=el('cimeRegionCanvas');if(!canvas||!bitmap)return;
    const ctx=canvas.getContext('2d');ctx.drawImage(bitmap,0,0,canvas.width,canvas.height);
    const box=(r,label,color)=>{
      const x=r.x*canvas.width,y=r.y*canvas.height,w=r.w*canvas.width,h=r.h*canvas.height;
      ctx.fillStyle='#10182755';ctx.fillRect(x,y,w,h);
      ctx.strokeStyle=color;ctx.lineWidth=Math.max(2,canvas.width/300);ctx.strokeRect(x,y,w,h);
      if(label){ctx.fillStyle=color;ctx.font='bold '+Math.max(16,canvas.width/35)+'px system-ui';ctx.fillText(String(label),x+5,y+Math.max(18,canvas.width/32));}
    };
    regions.forEach((r,i)=>box(r,i+1,'#7cf4c5'));
    if(drag)box(cimeRegionRect(drag.start,drag.end),'','#ffd278');
    if(!rebuild)return;
    const list=el('cimeRegionList');list.replaceChildren();
    regions.forEach((r,i)=>{
      const b=document.createElement('button');b.type='button';b.className='btn';
      b.textContent='Remover área '+(i+1);b.disabled=running;
      b.onclick=()=>{regions.splice(i,1);draw();};list.appendChild(b);
    });
    el('cimeRegionRun').disabled=running||!regions.length;
  }
  function point(ev){
    const rect=el('cimeRegionCanvas').getBoundingClientRect();
    return {x:Math.max(0,Math.min(1,(ev.clientX-rect.left)/Math.max(1,rect.width))),
            y:Math.max(0,Math.min(1,(ev.clientY-rect.top)/Math.max(1,rect.height)))};
  }
  async function start(file){
    close();const token=generation;
    const panel=el('cimeRegionPanel');if(!panel)return;
    panel.hidden=false;el('preview').style.display='none';el('cimeRegionStatus').textContent='Preparando a imagem…';
    el('cimeRegionResults').replaceChildren();el('cimeRegionCancel').hidden=true;
    try{
      const image=await createImageBitmap(file);
      if(token!==generation){image.close();return;}
      bitmap=image;
      const canvas=el('cimeRegionCanvas'),scale=Math.min(1,1000/Math.max(image.width,image.height));
      canvas.width=Math.max(1,Math.round(image.width*scale));canvas.height=Math.max(1,Math.round(image.height*scale));
      el('cimeRegionStatus').textContent='Arraste sobre cada capa ou use uma divisão pronta. Máximo de 6 áreas.';
      draw();
    }catch(error){if(token===generation)el('cimeRegionStatus').textContent='Não foi possível abrir esta imagem.';}
  }
  async function crop(r){
    const x=Math.floor(r.x*bitmap.width),y=Math.floor(r.y*bitmap.height);
    const w=Math.max(1,Math.min(bitmap.width-x,Math.round(r.w*bitmap.width)));
    const h=Math.max(1,Math.min(bitmap.height-y,Math.round(r.h*bitmap.height)));
    const scale=Math.min(1,1400/Math.max(w,h)),c=document.createElement('canvas');
    c.width=Math.max(1,Math.round(w*scale));c.height=Math.max(1,Math.round(h*scale));
    c.getContext('2d',{alpha:false}).drawImage(bitmap,x,y,w,h,0,0,c.width,c.height);
    return new Promise((resolve,reject)=>c.toBlob(blob=>{c.width=1;c.height=1;blob?resolve(blob):reject(Error('Recorte indisponível.'));},'image/jpeg',.88));
  }
  function showResult(index,data,error){
    const box=document.createElement('section');box.className='panel-box';
    const title=document.createElement('b');title.textContent='Área '+(index+1);box.appendChild(title);
    const rows=cimeRegionResults(data);
    if(!rows.length){
      const p=document.createElement('p');p.textContent=error?'Não foi possível consultar esta área.':'Nenhuma correspondência confirmada. Ajuste a área ou pesquise pelo nome.';box.appendChild(p);
    }else{
      const p=document.createElement('p');p.textContent=data?.identity_verified?'A primeira correspondência foi verificada. Confira antes de adicionar.':'Sugestões do catálogo. Confira qual corresponde à imagem.';box.appendChild(p);
      rows.forEach(item=>{
        const b=document.createElement('button');b.type='button';b.className='btn';
        b.textContent=String(item.title||item.title_english);b.onclick=()=>openDetails(item);box.appendChild(b);
      });
    }
    el('cimeRegionResults').appendChild(box);
  }
  async function identify(){
    if(!bitmap||!regions.length||running)return;
    running=true;controller=new AbortController();const token=generation,signal=controller.signal;
    el('cimeRegionCancel').hidden=false;
    el('cimeRegionResults').replaceChildren();draw();
    try{
      for(let i=0;i<regions.length;i++){
        if(token!==generation||signal.aborted)return;
        el('cimeRegionStatus').textContent='Consultando área '+(i+1)+' de '+regions.length+'…';
        try{
          const blob=await crop(regions[i]);
          const requestSignal=typeof AbortSignal.any==='function'&&typeof AbortSignal.timeout==='function'
            ?AbortSignal.any([signal,AbortSignal.timeout(60000)]):signal;
          const data=await api('/api/vision/identify',{method:'POST',body:blob,signal:requestSignal});
          if(token!==generation)return;
          showResult(i,data,null);
        }catch(error){if(token!==generation||signal.aborted)return;showResult(i,null,error);}
      }
      if(token===generation)el('cimeRegionStatus').textContent='Consulta concluída. Abra cada sugestão para conferir.';
    }finally{if(token===generation){
      if(signal.aborted)el('cimeRegionStatus').textContent='Consulta interrompida.';
      el('cimeRegionCancel').hidden=true;running=false;controller=null;draw();
    }}
  }
  document.addEventListener('DOMContentLoaded',()=>{
    const canvas=el('cimeRegionCanvas');if(!canvas)return;
    canvas.addEventListener('pointerdown',ev=>{
      if(!bitmap||running||regions.length>=6)return;
      const p=point(ev);drag={start:p,end:p};canvas.setPointerCapture(ev.pointerId);ev.preventDefault();
    });
    canvas.addEventListener('pointermove',ev=>{if(!drag)return;drag.end=point(ev);draw(false);});
    canvas.addEventListener('pointerup',ev=>{
      if(!drag)return;const r=cimeRegionRect(drag.start,point(ev));drag=null;
      if(r.w>=.03&&r.h>=.03)regions.push(r);
      draw();
    });
    canvas.addEventListener('pointercancel',()=>{drag=null;draw();});
    document.querySelectorAll('[data-cime-region-grid]').forEach(b=>b.onclick=()=>{
      if(!bitmap||running)return;regions=cimeRegionGrid(b.dataset.cimeRegionGrid);draw();
    });
    el('cimeRegionClear').onclick=()=>{if(!running){regions=[];draw();}};
    el('cimeRegionRun').onclick=identify;
    el('cimeRegionCancel').onclick=()=>controller?.abort();
    el('imageDlg')?.addEventListener('close',close);
    el('visionMode')?.addEventListener('change',()=>{
      const file=el('imageInput')?.files?.[0];
      if(el('visionMode').value==='regions'&&file)void start(file);else close();
    });
  });
  window.cimeStartRegions=start;window.cimeCloseRegions=close;
  })();
}
