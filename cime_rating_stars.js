/* Estrelas vetoriais do Cime. A nota pessoal nunca é alterada por esta apresentação. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.CimeRatingStars = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  function parse(value) {
    if (typeof value === 'string') {
      value = value.trim();
      if (!/^(?:\d+(?:[.,]\d+)?|[.,]\d+)$/.test(value)) return null;
      value = Number(value.replace(',', '.'));
    } else if (typeof value !== 'number') return null;
    return Number.isFinite(value) && value >= 0 && value <= 10 ? value : null;
  }
  function band(value) {
    const n = parse(value);
    return n === null ? null : Math.floor(n);
  }
  function display(value) {
    const n = parse(value);
    if (n === null) return '';
    // Keep extra decimal places within their own band when displaying one decimal.
    const tenths = n === 10 ? 100 : Math.min(99, Math.floor(n * 10));
    return (tenths / 10).toFixed(1);
  }

  const palettes = [
    ['#a9bad2','#52647e','#26354b','#182538','#d4e1f3'],
    ['#d0f7ff','#51bde9','#16709c','#164164','#8ce6ff'],
    ['#edf4ff','#94a9bd','#52677d','#28394f','#c6d5e4'],
    ['#e2faff','#50b9ff','#1765cc','#12346d','#80dfff'],
    ['#ffe4b3','#d39554','#92522f','#4c2c24','#ffcf83'],
    ['#f6e2ff','#bf82ff','#7743dc','#3a236c','#e1b4ff'],
    ['#fff4a8','#ffbf3e','#e77818','#9a3d13','#ffe187'],
    ['#ffffff','#d0e3f5','#829ab7','#425671','#e1f0ff'],
    ['#f3d3ff','#c07cff','#7534cf','#3e1a80','#ffd46f'],
    ['#ffe0e5','#ff6075','#c72545','#721b34','#ffb6c4'],
    ['#fffbd1','#ffdd61','#e89921','#9a4c13','#fff2a0']
  ];
  const points = [[50,8],[61,34],[90,37],[68,56],[75,86],[50,71],[25,86],[32,56],[10,37],[39,34]];
  function coords(p) { return p.map(function (v) { return v.join(','); }).join(' '); }
  function sparkle(x, y, size, color) {
    return '<path d="M'+x+' '+(y-size)+' L'+(x+size*.28)+' '+(y-size*.28)+' L'+(x+size)+' '+y+' L'+(x+size*.28)+' '+(y+size*.28)+' L'+x+' '+(y+size)+' L'+(x-size*.28)+' '+(y+size*.28)+' L'+(x-size)+' '+y+' L'+(x-size*.28)+' '+(y-size*.28)+'Z" fill="'+color+'"/>';
  }
  function decoration(i, color) {
    if (i === 0) return '';
    if (i === 1 || i === 3 || i === 9) {
      return sparkle(16,22,4,color)+sparkle(84,19,3,color)+sparkle(90,65,3,color)+sparkle(15,70,2,color);
    }
    if (i === 2) {
      return '<g fill="none" stroke="'+color+'" stroke-width="1.3" opacity=".85"><path d="M6 10L32 34M6 10L48 14M6 10L12 55M14 20L27 18L33 28L25 36L13 39M23 27L35 25L41 31M8 48L22 42L28 49"/></g>';
    }
    if (i === 4) {
      return '<g fill="none" stroke="'+color+'" stroke-width="2" stroke-linecap="round"><path d="M12 76Q7 60 18 51M88 76Q93 60 82 51M13 68l-5 -5m7 -2l-3 -6m75 13l5 -5m-7 -2l3 -6"/></g>';
    }
    if (i === 5 || i === 7) {
      return '<ellipse cx="50" cy="49" rx="46" ry="19" transform="rotate(-24 50 49)" fill="none" stroke="'+color+'" stroke-width="2.4"/>'+sparkle(88,30,4,color)+sparkle(12,65,3,color);
    }
    if (i === 6) {
      return '<g fill="none" stroke="'+color+'" stroke-width="2.5" stroke-linecap="round"><path d="M7 54L32 32M5 42L24 27M12 62L29 47M20 70L34 57"/></g>'+sparkle(85,24,4,color);
    }
    if (i === 8) {
      return '<path d="M35 16L31 6L42 11L50 2L58 11L69 6L65 16Z" fill="#ffd46f" stroke="#8a4b17" stroke-width="1.5"/>'+sparkle(14,24,4,color)+sparkle(86,24,4,color);
    }
    let rays = '';
    for (let j=0;j<12;j++) {
      const a=j*Math.PI/6, x=50+44*Math.cos(a), y=48+44*Math.sin(a);
      rays += '<path d="M'+(50+38*Math.cos(a)).toFixed(1)+' '+(48+38*Math.sin(a)).toFixed(1)+'L'+x.toFixed(1)+' '+y.toFixed(1)+'"/>';
    }
    return '<g fill="none" stroke="'+color+'" stroke-width="2" stroke-linecap="round">'+rays+'</g>'+sparkle(50,3,3,color);
  }
  function symbol(i) {
    const p=palettes[i], outline=coords(points);
    let facets='';
    for (let j=0;j<points.length;j++) {
      const fill = j%3===0?p[0]:j%3===1?p[2]:p[1];
      facets += '<polygon points="50,49 '+coords([points[j],points[(j+1)%points.length]])+'" fill="'+fill+'" opacity="'+(i===0?'.62':'.93')+'"/>';
    }
    return '<symbol id="cime-rating-tier-'+i+'" viewBox="0 0 100 100">'+
      decoration(i,p[4])+
      '<polygon points="'+outline+'" fill="'+p[3]+'" stroke="#101827" stroke-width="7" stroke-linejoin="round"/>'+
      '<polygon points="'+outline+'" fill="url(#cime-rating-gradient-'+i+')"/>'+facets+
      '<polygon points="'+outline+'" fill="none" stroke="'+p[4]+'" stroke-width="2.5" stroke-linejoin="round"/>'+
      '<path d="M50 12L42 35L17 39" fill="none" stroke="'+p[0]+'" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'+
      '</symbol>';
  }
  function sprite() {
    let defs='';
    palettes.forEach(function (p,i) {
      defs += '<linearGradient id="cime-rating-gradient-'+i+'" x1="0" y1="0" x2="1" y2="1"><stop stop-color="'+p[0]+'"/><stop offset="1" stop-color="'+p[3]+'"/></linearGradient>';
    });
    return '<svg id="cime-rating-symbols" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false" style="position:absolute;width:0;height:0;overflow:hidden"><defs>'+defs+'</defs>'+palettes.map(function (_,i) {return symbol(i);}).join('')+'</svg>';
  }
  function ensure(doc) {
    if (!doc.getElementById('cime-rating-symbols')) doc.body.insertAdjacentHTML('afterbegin',sprite());
  }
  function markup(value, variant) {
    const tier=band(value);
    if (tier === null) return '';
    const kind=['cover','home','inline','preview'].includes(variant)?variant:'cover';
    const label='Nota '+display(value)+' de 10, estrela '+tier;
    return '<span class="cime-star-badge is-'+kind+'" role="img" aria-label="'+label+'" title="'+label+'">'+
      '<svg class="cime-star-art" viewBox="0 0 100 100" aria-hidden="true" focusable="false"><use href="#cime-rating-tier-'+tier+'"></use></svg>'+
      '<span class="cime-star-value" aria-hidden="true">'+display(value)+'</span></span>';
  }
  function audit(items) {
    if (!Array.isArray(items)) return [];
    return items.reduce(function (rows,item) {
      if (!item || item.rating === null || item.rating === undefined || String(item.rating).trim() === '') return rows;
      const n=parse(item.rating);
      if (n === null) {
        rows.push({name:String(item.name||'Título sem nome'),original:String(item.rating),previous:null,tier:null,invalid:true});
        return rows;
      }
      const oldNumber=Number(item.rating);
      const previous=!Number.isFinite(oldNumber)||oldNumber<1?null:Math.max(1,Math.min(10,Math.round(oldNumber)));
      const tier=Math.floor(n);
      if (previous !== tier) rows.push({name:String(item.name||'Título sem nome'),original:String(item.rating),previous:previous,tier:tier,invalid:false});
      return rows;
    },[]);
  }
  return {band:band,display:display,markup:markup,sprite:sprite,ensure:ensure,audit:audit};
});

