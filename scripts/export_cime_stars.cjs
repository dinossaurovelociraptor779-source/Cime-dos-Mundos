const fs=require('node:fs');
const path=require('node:path');
const stars=require('../cime_rating_stars.js');
const definitions=stars.sprite().replace(/^<svg[^>]*>/,'').replace(/<\/svg>$/,'');
const cards=Array.from({length:11},(_,i)=>{
  const x=20+(i%6)*156, y=80+Math.floor(i/6)*157;
  const range=i===10?'10.0':i+'.0–'+i+'.9';
  return '<g transform="translate('+x+' '+y+')"><rect width="144" height="145" rx="16" fill="#1a2438" stroke="#394961"/>'+
    '<use href="#cime-rating-tier-'+i+'" x="24" y="3" width="96" height="96"/>'+
    '<rect x="39" y="92" width="66" height="25" rx="8" fill="#101827" stroke="#9caec9"/>'+
    '<text x="72" y="110" text-anchor="middle" font-size="16" font-weight="700" fill="#fff">'+i+'.0</text>'+
    '<text x="72" y="134" text-anchor="middle" font-size="13" fill="#dce6f5">'+range+'</text></g>';
}).join('');
const svg='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 956 410" font-family="system-ui,sans-serif">'+
  '<defs>'+definitions+'</defs><rect width="956" height="410" rx="20" fill="#101624"/>'+
  '<text x="20" y="38" fill="#fff" font-size="26" font-weight="700">Estrelas do Cime</text>'+
  '<text x="20" y="61" fill="#c5d3e7" font-size="15">Faixas de avaliação de 0,0 a 10,0</text>'+cards+'</svg>\n';
const target=process.argv[2]||path.join(__dirname,'..','docs','estrelas-cime.svg');
fs.writeFileSync(target,svg);
