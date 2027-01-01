const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const html=fs.readFileSync('app.html','utf8');
function section(start,end){
  const a=html.indexOf(start),b=html.indexOf(end,a);
  assert.ok(a>=0&&b>a,'source section exists');
  return html.slice(a,b);
}
function base(extra={}){
  const storage=new Map();
  const context=vm.createContext({
    window:{addEventListener(){}},document:{addEventListener(){},hidden:false},
    navigator:{onLine:true},titles:[],libraryVisible:0,
    localStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v)},
    titleCacheKey:()=> 'user:1',populateGenreFilter(){},render(){},$:()=>null,
    structuredClone,Date,Promise,Map,Set,Error,JSON,Number,
    setTimeout:()=>1,clearTimeout(){},...extra
  });
  return {context,storage};
}
function run(c,code){return vm.runInContext(code,c);}
test('restaura a cópia mais recente e mantém todos os campos de uma biblioteca grande',async()=>{
  const {context:c,storage}=base();
  const titles=Array.from({length:750},(_,id)=>({id,rating:8.4,seasons:[{rating:9}],progress:3,favorite:true,notes:'nota',cover:'capa'}));
  storage.set('user:1',JSON.stringify({savedAt:20,titles}));
  run(c,section('// CIME_LIBRARY_CACHE_BEGIN','// CIME_LIBRARY_CACHE_END'));
  c.cimeLibraryDbOperation=async()=>({savedAt:10,titles:[{id:0}]});
  assert.equal(await run(c,'restoreLibraryCache()'),true);
  assert.equal(c.titles.length,750);
  assert.equal(c.titles[749].seasons[0].rating,9);
  assert.equal(c.window.__cimeLibraryComplete,true);
});
test('falha de armazenamento não apaga a cópia anterior',async()=>{
  const {context:c,storage}=base();
  storage.set('user:1','[{"id":1}]');
  run(c,section('// CIME_LIBRARY_CACHE_BEGIN','// CIME_LIBRARY_CACHE_END'));
  c.cimeLibraryDbOperation=async()=>{throw Error('unavailable')};
  c.localStorage.setItem=()=>{throw Error('full')};
  c.window.__cimeLibraryComplete=true;c.titles=[{id:2}];
  assert.equal(await run(c,'saveLibraryCache()'),false);
  assert.equal(storage.get('user:1'),'[{"id":1}]');
});
test('uma cópia de outra conta não é restaurada',async()=>{
  const {context:c,storage}=base();
  storage.set('user:2','[{"id":2}]');
  run(c,section('// CIME_LIBRARY_CACHE_BEGIN','// CIME_LIBRARY_CACHE_END'));
  c.cimeLibraryDbOperation=async()=>null;
  assert.equal(await run(c,'restoreLibraryCache()'),false);
  assert.equal(c.titles.length,0);
});
test('quota bloqueia gravações e permite consultas POST sem reenviar alterações',async()=>{
  const calls=[];
  const {context:c}=base({
    AbortController,DOMException,performance,
    cimeShowOfflineBanner(){},cimeScheduleDatabaseProbe(){},
    fetch:async(url,opt)=>{
      calls.push([url,opt.method]);
      if(url==='/api/bootstrap')return {ok:false,status:503,json:async()=>({code:'CIME_DATABASE_QUOTA_EXCEEDED',error:'Quota'})};
      return {ok:true,status:200,json:async()=>({results:[]})};
    }
  });
  run(c,section('const cimeGetCache=','async function apiBlob('));
  await assert.rejects(run(c,"api('/api/bootstrap')"),e=>e.code==='CIME_DATABASE_QUOTA_EXCEEDED');
  await assert.rejects(run(c,"api('/api/titles',{method:'POST'})"),/Não foi possível salvar/);
  await run(c,"api('/api/anime/catalog-batch',{method:'POST'})");
  assert.equal(calls.length,2);
  assert.equal(calls[1][0],'/api/anime/catalog-batch');
});
test('resposta incompleta não substitui biblioteca e recuperação exige resposta completa',async()=>{
  let response={titles:[],stats:{total:2}},saved=0,hidden=0,shown=[];
  const {context:c}=base({
    api:async()=>response,window:{__cimeLibraryComplete:true,addEventListener(){}},
    c5CommunityInit(){},saveLibraryCache:async()=>{saved++},
    cimeShowOfflineBanner:r=>shown.push(r),cimeHideOfflineBanner:()=>hidden++,
    cimeMarkDatabaseUnavailable(){},cimeScheduleDatabaseProbe(){},cimeInvalidateApiCache(){},
    cimeDatabaseState:null,cimeLastProbeAt:0,cimeProbeFailures:0,cimeRetryTimer:null,
    CIME_DATABASE_RETRY_MS:60000
  });
  c.titles=[{id:1},{id:2}];
  run(c,section('async function load(){','function cimeShowOfflineBanner'));
  await run(c,'load()');
  assert.equal(c.titles.length,2);assert.equal(saved,0);assert.equal(hidden,0);
  assert.equal(shown[0],'incomplete');
  response={titles:[{id:1},{id:2},{id:3}],stats:{total:3},user:{id:1}};
  await run(c,'load()');
  assert.equal(c.titles.length,3);assert.equal(saved,1);assert.equal(hidden,1);
});
test('aviso de quota usa um único elemento e não se duplica',()=>{
  const elements=new Map();
  function element(){
    return {dataset:{},style:{},setAttribute(){},replaceChildren(...children){this.children=children;},remove(){elements.delete(this.id);}};
  }
  const document={createElement:element,body:{appendChild:e=>elements.set(e.id,e)},addEventListener(){}};
  const {context:c}=base({document,$:id=>elements.get(id),cimeDatabaseState:null,load(){},CIME_DATABASE_RETRY_MS:60000,cimeProbeFailures:1,cimeRetryTimer:null});
  run(c,section('function cimeShowOfflineBanner','function showToast'));
  run(c,"cimeShowOfflineBanner('neon_quota')");
  const first=elements.get('cimeOfflineBanner');
  run(c,"cimeShowOfflineBanner('neon_quota')");
  assert.equal(elements.size,1);assert.equal(elements.get('cimeOfflineBanner'),first);
  assert.match(first.children[0].textContent,/Banco temporariamente indisponível/);
  c.cimeDatabaseState={reason:'neon_quota'};
  run(c,"cimeShowOfflineBanner('network')");
  assert.match(first.children[0].textContent,/Banco temporariamente indisponível/);
  run(c,'cimeHideOfflineBanner()');assert.equal(elements.size,0);
});

test('filtro móvel sem origem selecionada preserva os títulos',()=>{
  const {context:c}=base({advancedFilters:{category:'all',status:'all',genre:'all',seasons:'all',favorite:'all',cover:'all',progress:'all'}});
  run(c,section('function applyAdvancedFilterToList','let libraryVisible='));
  assert.equal(run(c,'applyAdvancedFilterToList([{id:1},{id:2}]).length'),2);
});

test('falha de conexão após quota não remove o aviso confirmado',()=>{
  const shown=[];
  const {context:c}=base({cimeShowOfflineBanner:r=>shown.push(r),cimeScheduleDatabaseProbe(){}});
  run(c,section('const cimeGetCache=','async function apiBlob('));
  run(c,"cimeMarkDatabaseUnavailable('CIME_DATABASE_QUOTA_EXCEEDED')");
  run(c,"cimeMarkDatabaseUnavailable('CIME_DATABASE_TIMEOUT')");
  assert.equal(run(c,"cimeDatabaseState.reason"),'neon_quota');
  assert.deepEqual(shown,['neon_quota']);
});
