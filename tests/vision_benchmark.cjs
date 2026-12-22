// Execute depois de python tests/vision_benchmark.py
const fs = require('node:fs');
const html = fs.readFileSync('app.html','utf8');
const start = html.indexOf('function cimeScreenHeadings(');
const end = html.indexOf('\n}', start) + 2;
if (start < 0 || end < 2) throw Error('Função de títulos ausente');
const headings = new Function(html.slice(start,end) + ';return cimeScreenHeadings')();
const cases = JSON.parse(fs.readFileSync('vision-benchmark.json','utf8'));
const norm = x => String(x).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/[^a-z0-9]+/g,' ').trim();
let top1=0, top3=0, total=0, clean=0, cleanTotal=0;
for(const c of cases){
  const suggestions=headings(c.lines);
  if(!c.expected){console.log(c.kind, 'sem título', suggestions);continue;}
  const expected=norm(c.expected), matches=suggestions.map(x=>norm(x)===expected);
  const first=!!matches[0], three=matches.slice(0,3).some(Boolean);
  total++; if(first)top1++; if(three)top3++;
  if(c.kind==='clean'){cleanTotal++;if(three)clean++;}
  console.log(c.kind, JSON.stringify({expected:c.expected,first,three,suggestions:suggestions.slice(0,3)}));
}
console.log(JSON.stringify({total,top1,top3,clean,cleanTotal}));
if(clean!==cleanTotal)throw Error('Regressão em títulos limpos');
