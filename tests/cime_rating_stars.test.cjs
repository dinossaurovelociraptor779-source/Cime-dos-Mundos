const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const stars=require('../cime_rating_stars.js');
const html=fs.readFileSync(path.join(__dirname,'..','app.html'),'utf8');
test('todas as 101 notas usam exclusivamente sua própria faixa',()=>{
  for(let tenths=0;tenths<=100;tenths++){
    const value=tenths/10, expected=Math.floor(tenths/10);
    assert.equal(stars.band(value),expected);
    const markup=stars.markup(value,'cover');
    assert.match(markup,new RegExp('href="#cime-rating-tier-'+expected+'"'));
    assert.ok(markup.includes('>'+value.toFixed(1)+'</span>'));
    assert.ok(markup.includes('estrela '+expected+'"'));
  }
});
test('fronteiras, valores antigos e zero permanecem distintos',()=>{
  for(const [v,t] of [[0,0],[0.9,0],[1,1],[1.9,1],[7.49,7],[7.5,7],[7.9,7],[7.99,7],[8,8],[8.9,8],[9.9,9],[10,10],['7,9',7]]){
    assert.equal(stars.band(v),t);
  }
  assert.equal(stars.display(7.99),'7.9');
  assert.equal(stars.display('0,0'),'0.0');
  for(const v of [null,undefined,'',' ',false,{},-0.1,10.01,'abc',NaN,Infinity]){
    assert.equal(stars.band(v),null);
    assert.equal(stars.markup(v,'cover'),'');
  }
});
test('cada arte possui um símbolo sem números gravados',()=>{
  const sprite=stars.sprite();
  for(let i=0;i<=10;i++) assert.equal((sprite.match(new RegExp('id="cime-rating-tier-'+i+'"','g'))||[]).length,1);
  assert.equal((sprite.match(/<text\b/g)||[]).length,0);
  assert.equal((stars.markup(0,'preview').match(/cime-star-value/g)||[]).length,1);
  assert.match(stars.markup(7,'invalid'),/is-cover/);
});
test('auditoria é somente leitura e distingue nota zero de nota ausente',()=>{
  const items=[{name:'A',rating:7.9},{name:'B',rating:8},{name:'C',rating:0},{name:'D',rating:null},{name:'E',rating:'inválida'}];
  const original=JSON.stringify(items);
  const rows=stars.audit(items);
  assert.deepEqual(rows.map(r=>[r.name,r.previous,r.tier,r.invalid]),[['A',8,7,false],['C',null,0,false],['E',null,null,true]]);
  assert.equal(JSON.stringify(items),original);
});
test('a interface carrega e usa o módulo de estrelas',()=>{
  assert.ok(html.includes('/cime_rating_stars.js'));
  assert.ok(html.includes('/cime_rating_stars.css'));
  assert.ok(html.includes('CimeRatingStars.markup'));
  assert.ok(!html.includes('Math.round(n)));\n const col='));
});
test('a interface usa a faixa correta e instala os símbolos uma única vez',()=>{
  const start=html.indexOf('function ensureCimeRatingSprite()');
  const end=html.indexOf('function ratingAuditHtml()',start);
  assert.ok(start>=0 && end>start);
  let installed=0;
  const doc={getElementById:()=>installed?{}:null,body:{insertAdjacentHTML:()=>{installed++;}}};
  const markup=new Function('CimeRatingStars','document',html.slice(start,end)+';return ratingStarMarkup;')(stars,doc);
  assert.match(markup(7.9,{},'cover'),/href="#cime-rating-tier-7"/);
  assert.match(markup(8,{},'inline'),/href="#cime-rating-tier-8"/);
  assert.match(markup(0,{},'home'),/href="#cime-rating-tier-0"/);
  assert.equal(markup(null,{},'cover'),'');
  assert.equal(installed,1);
});
test('filtro de gêneros não acrescenta ícone ao nome',()=>{
  assert.ok(!html.includes('🏷️ Todos os gêneros'));
  assert.ok(!html.includes('$${esc(genrePT(g))}'));
});

