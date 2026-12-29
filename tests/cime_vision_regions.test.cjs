const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {cimeScreenTitleGroups}=require('../cime_screen_titles.js');
const {cimeRegionRect,cimeRegionGrid,cimeRegionResults}=require('../cime_image_regions.js');
const html=fs.readFileSync('app.html','utf8');

function visionContext(){
  const start=html.indexOf('function cimeScreenHeadings('),end=html.indexOf('let cimeRecognitionPreviewUrl',start);
  assert.ok(start>=0&&end>start);
  const calls=[];
  const context=vm.createContext({
    cimeScreenTitleGroups,console,encodeURIComponent,
    api:async(url,opt)=>{
      const payload=JSON.parse(opt.body);calls.push(payload);
      const titles=['Aurora de Ferro','Coroa de Chuva','The Silver Orchard'];
      const matched=payload.queries.filter(q=>titles.includes(q));
      return {success:true,matched_queries:matched,results:matched.map(title=>({title,_match_score:95}))};
    }
  });
  vm.runInContext(html.slice(start,end),context);
  return {context,calls};
}
test('seleções normalizadas funcionam em qualquer direção e nas grades',()=>{
  assert.deepEqual(cimeRegionRect({x:.8,y:.9},{x:.2,y:.1}),{x:.2,y:.1,w:.6000000000000001,h:.8});
  assert.equal(cimeRegionGrid('cols').length,2);
  assert.equal(cimeRegionGrid('rows').length,2);
  assert.equal(cimeRegionGrid('grid').length,4);
  assert.deepEqual(cimeRegionResults({identity_verified:true,canonical_title:'Obra'}),[{title:'Obra',cover:''}]);
  assert.equal(cimeRegionResults({results:[{title:'A'},{title:'a'},{title:'B'}]}).length,2);
});
test('separa títulos inéditos de catálogos e ignora rótulos de gênero',()=>{
  const text='Netflix\nAurora de Ferro\nAventura, Fantasia • 2024\nCoroa de Chuva\nDrama, Romance • 2023\nThe Silver Orchard • 2022';
  assert.deepEqual(cimeScreenTitleGroups(text.split('\n')).map(g=>g[0]),['Aurora de Ferro','Coroa de Chuva','The Silver Orchard']);
  assert.equal(cimeScreenTitleGroups(['Continuar assistindo','Drama, Romance • 2024']).length,0);
});
test('reconhece metadados antes dos títulos e elimina repetições',()=>{
  const lines=['Ação, Fantasia • 2024','Aurora de Ferro','Drama, Romance • 2023','Coroa de Chuva'];
  assert.deepEqual(cimeScreenTitleGroups(lines).map(g=>g[0]),['Aurora de Ferro','Coroa de Chuva']);
  assert.equal(cimeScreenTitleGroups([...lines,...lines]).length,2);
});
test('busca vários títulos sem marca e em listas da Crunchyroll',async()=>{
  for(const brand of ['', 'Crunchyroll\nNovidades\nPopulares\n']){
    const {context,calls}=visionContext();
    const text=brand+'Aurora de Ferro • 2024\nCoroa de Chuva • 2023\nThe Silver Orchard • 2022';
    const result=await vm.runInContext('cimeBrowserOcrSearch(null,null,'+JSON.stringify({text})+')',context);
    assert.equal(result.isCatalog,true);
    assert.equal(result.results.length,3);
    assert.equal(calls[0].platform,brand?'crunchyroll':'mixed');
    assert.ok(calls[0].queries.length>=3);
  }
});
test('tela individual da Crunchyroll continua priorizando uma obra',async()=>{
  const {context}=visionContext();
  const result=await vm.runInContext('cimeBrowserOcrSearch(null,null,{text:"Crunchyroll\\nS1: The Quiet Planet\\nEpisode 3",detectOnly:true})',context);
  assert.equal(result.isCrunchyroll,true);
  assert.equal(cimeScreenTitleGroups(['Crunchyroll','S1: The Quiet Planet','Episode 3']).length,0);
});
