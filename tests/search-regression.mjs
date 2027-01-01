// Regressioni generiche Lumia: eseguire con `node tests/search-regression.mjs`
import fs from 'node:fs'; import vm from 'node:vm'; import assert from 'node:assert';
const html=fs.readFileSync(new URL('../index.html',import.meta.url),'utf8');
let code=html.match(/<script>([\s\S]*)<\/script>/)[1].replace(/\ninit\(\);\s*$/,'');
code+='\n;globalThis.__api={norm,extractBrand,normalizeOffer,relevance,groupOffers,strongMatch,queryVariants,catalogCandidates};';
const el=()=>({innerHTML:'',textContent:'',value:'',classList:{add(){},remove(){},toggle(){}},dataset:{},style:{},addEventListener(){},remove(){}});
const ctx={console,URL,performance,Date,Math,JSON,Promise,Set,Map,AbortController,setTimeout,clearTimeout,
 localStorage:{getItem:()=>null,setItem(){},removeItem(){}},
 document:{getElementById:()=>el(),addEventListener(){},createElement:()=>el(),head:{appendChild(){}}},
 navigator:{},indexedDB:{open:()=>{throw new Error('no idb')}},fetch:globalThis.fetch};
ctx.window=ctx;ctx.globalThis=ctx;vm.createContext(ctx);vm.runInContext(code,ctx);
const A=ctx.__api;
// 1) Un prodotto di catalogo senza brand non eredita il brand cercato.
const foreign=A.normalizeOffer({titolo:'BioNike Defence Sun 200ml',marca:'',prezzo:10,sito:'Farmasave'},'Estée Lauder Advanced Night Repair','catalog');
assert.notEqual(A.norm(foreign.marca),A.norm('Estée Lauder'));
assert.equal(A.relevance(foreign,'Estée Lauder Advanced Night Repair'),0);
// 2) Brand in qualsiasi posizione della frase.
const veralab=A.normalizeOffer({titolo:'VeraLab Luce Liquida 100 ml',prezzo:17,sito:'veralab.it'},'Luce liquida veralab','live');
assert.ok(A.relevance(veralab,'Luce liquida veralab')>=42);
// 3) Entità HTML decodificate e doppione stesso formato unificato.
const a=A.normalizeOffer({titolo:'CeraVe Detergente Idratante 473 ml',prezzo:10,sito:'A'},'CeraVe detergente idratante','live');
const b=A.normalizeOffer({titolo:'(L&#039;Oreal It CeraVe Detergente Idratante 473ml',prezzo:12,sito:'B'},'CeraVe detergente idratante','live');
assert.ok(!b.titolo.includes('&#039;'));
[a,b].forEach(o=>o.score=A.relevance(o,'CeraVe detergente idratante'));
assert.equal(A.groupOffers([a,b]).length,1);
// 4) Varianti generiche per i mancanti, senza regole per-prodotto.
assert.ok(A.queryVariants('Rhode Peptide Glazing Fluid').length>=1);
assert.ok(A.queryVariants('crema mani karite').length>=1);
// 5) Strong match richiede brand e parole distintive.
assert.equal(A.strongMatch([veralab],'VeraLab Luce Liquida'),true);
assert.equal(A.strongMatch([foreign],'Estée Lauder Advanced Night Repair'),false);
console.log('search-regression: OK');
