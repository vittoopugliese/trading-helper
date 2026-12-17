"use strict";

const el = id => document.getElementById(id);
const storage = window.ReformPlanningStorage;
const dates = window.ReformState;
const day = dates?.getTodayISO() ?? new Date().toLocaleDateString("sv-SE");
const fmt = n => n == null ? "s/d" : n.toLocaleString("es-AR", {maximumFractionDigits: 4});
const stamp = x => x.open_time.slice(0, 16).replace("T", " ") + " UTC";
const names = {ruptura: "ruptura", barrida: "barrida", dentro: "dentro del rango", ambigua: "ambigua"};
const kind = x => x.pattern.split("_")[0];
let exercise, answer;

function draw(x) {
  const bars = x.bars;
  const last = bars.at(-1);
  const hi = Math.max(...bars.map(b => b[1]));
  const lo = Math.min(...bars.map(b => b[2]));
  const maxVol = Math.max(1, ...bars.map(b => b[4]));
  const y = v => 16 + 151 * (hi - v) / (hi - lo || 1);
  const w = 550 / bars.length;
  const pieces = ['<rect x="' + (550-w) + '" width="' + w + '" height="238" rx="6" fill="#304457"/>'];
  for (const value of [x.ceiling, x.floor]) {
    pieces.push('<path d="M0 ' + y(value) + 'h550" stroke="#eac688" stroke-dasharray="5 4"/>',
      '<text x="558" y="' + (y(value)+5) + '" fill="#eac688" font-size="17">' + fmt(value) + '</text>');
  }
  bars.forEach(([o,h,l,c,v], i) => {
    const cx = (i + .5) * w;
    const color = c >= o ? "#84e4c3" : "#ff9587";
    const vol = 43 * v / maxVol;
    pieces.push('<g stroke="' + color + '"><path stroke-width="2" d="M' + cx + ' ' + y(h) + 'V' + y(l) + '"/>',
      '<path stroke-width="' + w*.57 + '" d="M' + cx + ' ' + y(o) + 'V' + (o === c ? y(c)+1 : y(c)) + '"/>',
      '<path stroke-width="' + w*.57 + '" opacity=".6" d="M' + cx + ' 235v-' + vol + '"/></g>');
  });
  el("chart").innerHTML = pieces.join("");
  el("prices").textContent = "Apertura " + fmt(last[0]) + " · Máx. " + fmt(last[1]) +
    " · Mín. " + fmt(last[2]) + " · Cierre " + fmt(last[3]);
  el("instrument").textContent = x.symbol + " · " + x.tf + " · " + x.source;
  el("time").textContent = "Replay · " + stamp(x);
}

function evidence(x) {
  const fp = x.footprint;
  const info = ["Volumen " + fmt(x.bars.at(-1)[4]) + " (" + fmt(x.volume_x) + "× la media)",
    "delta " + fmt(x.delta)];
  if (x.spike) info.push("pico ≥ " + fmt(x.threshold) + "×");
  if (x.pullback_quieter) info.push("retroceso con menor volumen");
  if (x.double_break) info.push("segunda ruptura tras retroceso");
  if (x.small_symmetric) info.push("vela pequeña y simétrica");
  if (x.retest) info.push("retesteo inmediato del nivel roto");
  if (fp) {
    info.push("POC de la vela " + fmt(fp.poc));
    if (fp.range_poc != null) info.push("POC previo " + fmt(fp.range_poc) +
      (fp.touch_range_poc ? " (tocado)" : " (sin tocar)"));
    if (fp.absorption_low == null) info.push("absorción sin datos");
    else if (fp.absorption_low || fp.absorption_high)
      info.push("absorción en " + (fp.absorption_low ? "mínimo" : "máximo"));
    else info.push("sin absorción detectada");
    if (fp.oi_change != null) info.push("cambio de interés abierto " + fmt(fp.oi_change));
  } else info.push("sin detalle por precio");
  return info.join(" · ");
}

async function read(url) {
  const res = await fetch(url, {cache: "no-store"});
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "No se pudo cargar el caso.");
  return data;
}

function historyList(data) {
  const list = el("entries");
  list.replaceChildren();
  const cursor = dates.parseISO(day);
  for (let i = 0; i < 7; i++, cursor.setDate(cursor.getDate()-1)) {
    const key = dates.formatISO(cursor);
    const record = data.guide[key]?.practice;
    if (!record) continue;
    const item = document.createElement("li");
    item.textContent = key + " · " + record.summary + (record.note ? " — " + record.note : "");
    list.append(item);
  }
  el("count").textContent = "Últimos 7 días · " + list.childElementCount + " de 7 prácticas";
  if (!list.childElementCount) list.textContent = "Acá vas a encontrar tus revisiones.";
}

function reveal(choice, done = false) {
  answer = choice;
  const x = exercise;
  const expected = kind(x);
  const side = x.pattern.endsWith("alta") ? "superior" : "inferior";
  el("choices").hidden = true;
  el("result").hidden = false;
  el("verdict").textContent = (answer === expected ? "Coincide" : "Elegiste " + names[answer]) +
    " · " + names[expected] + (expected === "dentro" ? "" : " " + side);
  el("explanation").textContent = expected === "dentro" ? "La vela completa quedó entre los dos límites." :
    (expected === "ruptura" ? "El cuerpo cerró fuera del rango por el límite " :
      "La mecha salió y el cierre volvió adentro por el límite ") +
      side + " (" + fmt(side === "superior" ? x.ceiling : x.floor) + ").";
  el("evidence").textContent = evidence(x);
  el("progress").textContent = done ? "Completada ✓" : "Revisión";
  el("title").textContent = done ? "Listo por hoy." : "Compará tu lectura.";
  el("instruction").textContent = done ? "Mañana vas a tener otra vela para practicar." : "Revisá el cierre y después el volumen.";
  el("save").textContent = done ? "Actualizar nota" : "Guardar y cerrar el día";
}

el("save").onclick = () => {
  try {
    if (!storage || !dates) throw new Error("Falta ../reformattorio para guardar la práctica.");
    if (dates.getTodayISO() !== day) throw new Error("Cambió el día. Recargá para empezar la práctica de hoy.");
    const data = storage.loadAppData();
    const entry = data.guide[day] ??= {};
    const summary = exercise.symbol + " " + stamp(exercise) + " · Elegiste " + names[answer] +
      " · Regla " + exercise.pattern.replace("_", " ");
    const note = el("note").value.trim();
    const previous = entry.practice;
    entry.practice = {answer, exercise, note, summary};
    entry.decision ||= "demo";
    const review = summary + (note ? " — " + note : "");
    if (!entry.review || entry.review === previous?.review) {
      entry.review = review;
      entry.practice.review = review;
    }
    storage.saveAppData(data);
    historyList(data);
    reveal(answer, true);
    el("status").textContent = "Guardado en este navegador.";
  } catch (error) {
    el("status").textContent = "No se guardó. " + error.message;
  }
};

el("refresh").onclick = async () => {
  el("refresh").disabled = true;
  el("latest").textContent = "Consultando…";
  try {
    const x = await read("/api/practice/latest");
    const age = Date.now() - Date.parse(x.open_time);
    const label = age >= 300000 && age < 600000 ? "Última vela cerrada" : "Histórico";
    el("latest").textContent = [label, x.source, "apertura " + stamp(x), x.pattern.replace("_"," "), evidence(x)].join(" · ");
  } catch (error) {
    el("latest").textContent = error.message;
  } finally {
    el("refresh").disabled = false;
  }
};

async function start() {
  el("day").textContent = day;
  let record;
  try {
    const data = storage.loadAppData();
    historyList(data);
    record = data.guide[day]?.practice;
  } catch {
    el("status").textContent = "Sin guardado local. Revisá el almacenamiento del navegador y la carpeta ../reformattorio.";
    el("save").disabled = true;
  }
  try {
    exercise = record?.exercise ?? await read("/api/practice?day=" + encodeURIComponent(day));
    draw(exercise);
    el("exercise").hidden = false;
    const range = fmt(exercise.floor) + " y " + fmt(exercise.ceiling);
    el("instruction").textContent = "Compará la vela resaltada con los límites de " + range + ".";
    el("rule").textContent = "Los límites son el mínimo y el máximo de las " + (exercise.bars.length-1) +
      " velas anteriores. Si cierra afuera es ruptura. Si solo sale la mecha y cierra adentro es barrida.";
    if (record) {
      el("note").value = record.note;
      reveal(record.answer, true);
    }
    for (const button of document.querySelectorAll("[data-answer]"))
      button.onclick = () => reveal(button.dataset.answer);
  } catch (error) {
    el("instruction").textContent = error.message;
  }
}
start();
