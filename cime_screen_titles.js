// Separates title candidates around visible year and genre labels in a screenshot.
// Catalog lookup still confirms each candidate before it is shown as a match.
function cimeScreenTitleGroups(lines) {
  const year=/\b(?:19|20)\d{2}\b/;
  const genres=/\b(?:fantasia|aventura|a[cç][aã]o|com[eé]dia|drama|romance|mist[eé]rio|terror|fic[cç][aã]o|anima[cç][aã]o|fantasy|adventure|action|comedy|horror|animation|romantic|sci-fi|slice of life)\b/gi;
  const ui=/^(?:netflix|crunchyroll|continuar(?: assistindo)?|assistir(?: agora)?|coment[aá]rios|favoritado|curtir|temporada|season|epis[oó]dio|episode|popular(?:es)?|novidades|trailer|detalhes|my list|minha lista|top 10|search|pesquisar)(?:\s*[:•·-].*|\s*)$/i;
  const clean=v=>String(v||'').replace(/(\p{L})\s+\|\s+(\p{L})/gu,'$1 I $2').replace(/^\s*\d{1,2}[.)]\s+/,'').replace(/\s+/g,' ').trim();
  const key=v=>clean(v).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
  const genreOnly=v=>{
    const matches=v.match(genres)||[];
    const rest=v.replace(genres,' ').replace(/\b(?:e|and|ou|or)\b/gi,' ').replace(/[\s,•·|/–—:-]+/g,'');
    return matches.length>0&&!rest;
  };
  const meta=v=>v.length<=110&&(year.test(v)||(v.match(genres)||[]).length>=2);
  const plausible=v=>v.length>=3&&v.length<=96&&v.split(/\s+/).length<=11&&
    (v.match(/\p{L}/gu)||[]).length>=3&&!ui.test(v)&&!genreOnly(v)&&!meta(v)&&
    !/^\d|https?:|[.!?]\s+[\p{L}]/u.test(v)&&!/[。]$/.test(v);
  const rows=Array.isArray(lines)?lines.map(clean).filter(Boolean):[];
  const groups=[],seen=new Set();
  for(let i=0;i<rows.length&&groups.length<10;i++){
    const row=rows[i];
    if(!meta(row))continue;
    const options=[];
    const add=v=>{v=clean(v).replace(/[•·|,;–—:\s-]+$/g,'').trim();if(plausible(v)&&!options.some(x=>key(x)===key(v)))options.push(v);};
    const y=row.match(year);
    if(y&&y.index>0){
      const prefix=row.slice(0,y.index).split(/[•·|]/)[0].trim();
      add(prefix);
    }
    if(!options.length){
      const previous=[];
      for(let j=i-1;j>=0&&previous.length<3;j--){
        if(meta(rows[j])||ui.test(rows[j])||!plausible(rows[j]))break;
        previous.unshift(rows[j]);
      }
      if(previous.length>=2&&previous.at(-1).split(/\s+/).length===1)add(previous.slice(-2).join(' '));
      if(previous.length)add(previous.at(-1));
      if(previous.length>=2)add(previous.slice(-2).join(' '));
      if(previous.length>=3)add(previous.join(' '));
    }
    if(!options.length){
      for(let j=i+1;j<rows.length&&j<=i+2;j++){
        if(meta(rows[j])||ui.test(rows[j]))break;
        add(rows[j]);
      }
    }
    if(options.length&&seen.has(key(options[0]))){
      // Some layouts put the metadata before the next card's title.
      options.length=0;
      for(let j=i+1;j<rows.length&&j<=i+2;j++){
        if(meta(rows[j])||ui.test(rows[j]))break;
        add(rows[j]);
        if(options.length)break;
      }
    }
    if(!options.length)continue;
    const k=key(options[0]);
    if(!k||seen.has(k))continue;
    seen.add(k);groups.push(options.slice(0,3));
  }
  return groups;
}
if(typeof module!=='undefined'&&module.exports)module.exports={cimeScreenTitleGroups};
