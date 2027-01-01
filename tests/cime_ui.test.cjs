// Execute with: node --test tests/cime_ui.test.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '..', 'app.html'), 'utf8');
function extract(name) {
  const start = html.indexOf('function ' + name + '(');
  if (start < 0) throw new Error('Function missing: ' + name);
  const end = html.indexOf('\n}', start);
  if (end < 0) throw new Error('Function end missing: ' + name);
  return html.slice(start, end + 2);
}
const ratingBand = new Function('CimeRatingStars',extract('ratingBand') + ';return ratingBand')(require('../cime_rating_stars.js'));
const parseTomatoPdfLines = new Function(extract('parseTomatoPdfLines') + ';return parseTomatoPdfLines')();
test('faixas decimais não se sobrepõem', () => {
  for (const [input, expected] of [[0,0],[0.9,0],[1,1],[1.9,1],[2,2],[7.9,7],[8,8],[8.9,8],[9,9],[9.9,9],[10,10]]) {
    assert.equal(ratingBand(input), expected);
  }
  for (const input of [null, undefined, '', -1, 10.1, 'abc']) assert.equal(ratingBand(input), null);
});
test('linhas de PDF preservam datas e temporadas e removem duplicatas idênticas', () => {
  const rows = parseTomatoPdfLines(['Histórico', 'One Piece T2 EP 3 2025-01-02', 'One Piece T2 EP 3 2025-01-02', 'Naruto 02/03/2025', 'Página 2']);
  assert.equal(rows.length, 2);
  assert.deepEqual(rows[0], {title:'One Piece', watched_at:'2025-01-02', season:2, episode:3});
  assert.equal(rows[1].title, 'Naruto');
});
test('scripts inline compilam', () => {
  for (const match of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
    if (/\bsrc=|application\/(?:json|ld\+json)|type=["']module/.test(match[1])) continue;
    assert.doesNotThrow(() => new Function(match[2]));
  }
});

test('capturas priorizam títulos próximos ao ano', () => {
  const headings = new Function(extract('cimeScreenHeadings') + ';return cimeScreenHeadings')();
  assert.equal(headings(['Continuar', 'Amagami-san Chi no', 'Enmusubi', 'Comédia, Romance • 2024'])[0], 'Amagami-san Chi no Enmusubi');
  assert.equal(headings(['Continuar', 'Orient', 'Fantasia histórica • 2021'])[0], 'Orient');
});

