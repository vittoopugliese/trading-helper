// Prueba sin navegador. Usa los módulos reales del repo vecino sin tocar su estado.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const root = path.resolve(__dirname, "..");
const values = new Map();
const localStorage = {
  getItem: k => values.get(k) ?? null,
  setItem: (k,v) => values.set(k,v),
};
const sample = {
  source: "Binance", symbol: "HYPEUSDT", tf: "5m", open_time: "2026-01-01T00:00:00Z",
  bars: [[1,2,1,2,30],[2,3,1,1.5,50]], floor: 1, ceiling: 2, pattern: "barrida_alta",
  delta: 4, volume_x: 1.667, threshold: 1.5, spike: true,
};
let requests = 0;

async function load() {
  const nodes = {};
  const choices = ["ruptura","barrida","dentro"].map(answer => ({dataset:{answer}}));
  const document = {
    getElementById(id) {
      return nodes[id] ??= {replaceChildren(){this.childElementCount=0}, append(){this.childElementCount++}};
    },
    createElement: () => ({}), querySelectorAll: () => choices,
  };
  const html = fs.readFileSync(path.join(root,"web/static/hoy.html"),"utf8");
  for (const [,id] of html.matchAll(/id="([^"]+)"/g)) document.getElementById(id);
  const ctx = vm.createContext({document, localStorage, fetch: async () => {
    requests++;
    return {ok:true, json:async () => sample};
  }});
  ctx.window = ctx;
  for (const file of ["../reformattorio/js/storage.js", "../reformattorio/js/state.js", "web/static/hoy.js"]) {
    await vm.runInContext(fs.readFileSync(path.join(root,file),"utf8"), ctx, {filename:file});
  }
  return {nodes, choices, store:ctx.ReformPlanningStorage, day:ctx.ReformState.getTodayISO()};
}

(async () => {
  const {nodes,choices,store,day} = await load();
  const original = store.loadAppData();
  original.guide[day] = {decision:"rejected", review:"nota anterior"};
  store.saveAppData(original);
  choices[1].onclick();
  assert.match(nodes.verdict.textContent, /Coincide/);
  nodes.note.value = "mirar el cierre";
  nodes.save.onclick();
  const reload = await load();
  assert.equal(reload.nodes.note.value, "mirar el cierre");
  assert.equal(reload.nodes.title.textContent, "Listo por hoy.");
  assert.equal(requests, 1);
  const record = store.loadAppData().guide[day];
  assert.equal(record.decision, "rejected");
  assert.equal(record.review, "nota anterior");
  assert.equal(record.practice.answer, "barrida");
  console.log("OK · decisión, persistencia, recarga y notas previas");
})().catch(error => {console.error(error); process.exitCode=1});
