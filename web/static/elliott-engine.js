/* ELLIOTT tab: deterministic engine (reglas-pappe.yaml) + hybrid manual count. */
(() => {
  const el = id => document.getElementById(id);
  const C = { up: '#52d273', down: '#e8213f', gold: '#d4a437', cyan: '#23c8de', muted: '#8f86a3', cream: '#ece7f2' };
  const ZONE_COLORS = ['#23c8de', '#d4a437', '#b48cf2'];

  let chart = null, candles = null, countLine = null, innerLine = null, priceLines = [];
  let data = null;        // last /engine response
  let active = null;      // scenario drawn on the chart
  let manualPts = [];     // [{t: seconds, precio}]
  let bars = [];

  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const toSec = iso => Math.floor(Date.parse(iso) / 1000);
  const fmt = p => {
    if (p === null || p === undefined || Number.isNaN(p)) return '—';
    const a = Math.abs(p);
    return a >= 1000 ? p.toLocaleString('es-AR', { maximumFractionDigits: 0 }) : a >= 1 ? p.toFixed(2) : p.toPrecision(4);
  };

  async function api(path, opts = {}) {
    const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail || res.statusText));
    return body;
  }

  // ---------------------------------------------------------------- chart
  function buildChart() {
    const box = el('ee-chart');
    if (chart) chart.remove();
    chart = LightweightCharts.createChart(box, {
      autoSize: true,
      layout: { background: { color: '#12101a' }, textColor: C.cream, fontFamily: 'IBM Plex Mono, monospace' },
      grid: { vertLines: { color: '#221c30' }, horzLines: { color: '#221c30' } },
      rightPriceScale: { mode: ['1w', '3d', '1d'].includes(data.timeframe) ? 1 : 0 },  // 1 = log (DEC-3)
      timeScale: { rightOffset: 12, timeVisible: !['1w', '3d', '1d'].includes(data.timeframe) },
      crosshair: { mode: 0 },
    });
    candles = chart.addCandlestickSeries({
      upColor: C.up, downColor: C.down, wickUpColor: C.up, wickDownColor: C.down, borderVisible: false,
    });
    candles.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.22 } });
    bars = data.velas_ohlc;
    candles.setData(bars.map(b => ({ time: b.t, open: b.o, high: b.h, low: b.l, close: b.c })));
    const vol = chart.addHistogramSeries({ priceScaleId: 'vol', priceFormat: { type: 'volume' }, lastValueVisible: false, priceLineVisible: false });
    vol.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    vol.setData(bars.map(b => ({ time: b.t, value: b.v, color: b.c >= b.o ? 'rgba(82,210,115,0.4)' : 'rgba(232,33,63,0.4)' })));
    innerLine = chart.addLineSeries({ color: 'rgba(35,200,222,0.45)', lineWidth: 1, lineStyle: 0, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
    countLine = chart.addLineSeries({ color: C.cyan, lineWidth: 2, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
    chart.subscribeClick(onChartClick);
  }

  function clearOverlay() {
    priceLines.forEach(l => candles.removePriceLine(l));
    priceLines = [];
    countLine.setData([]);
    innerLine.setData([]);
    candles.setMarkers([]);
  }

  const isHighAt = (points, i) => {
    const next = points[i + 1], prev = points[i - 1];
    return (prev && points[i].precio > prev.precio) || (!prev && next && points[i].precio > next.precio);
  };

  function drawPoints(points, labels, color, inner = []) {
    // points: [{t, precio}] with origin first; labels: one per wave.
    // inner: per wave, null or {puntos, etiquetas} one degree lower (drawn thin, lowercase).
    countLine.applyOptions({ color });
    countLine.setData(points.map(p => ({ time: p.t, value: p.precio })));
    const nested = inner.some(Boolean);
    const markers = points.map((p, i) => ({
      time: p.t, position: isHighAt(points, i) ? 'aboveBar' : 'belowBar', color, shape: 'circle',
      text: i === 0 ? '0' : nested ? `(${labels[i - 1]})` : labels[i - 1],
    }));
    const path = new Map();
    inner.forEach(w => {
      if (!w) return;
      const pts = w.puntos.map(p => ({ t: toSec(p.t), precio: p.precio }));
      pts.forEach(p => path.set(p.t, p.precio));
      pts.slice(1, -1).forEach((p, j) => markers.push({
        time: p.t, position: isHighAt(pts, j + 1) ? 'aboveBar' : 'belowBar', color: C.muted, shape: 'circle', size: 0.5,
        text: w.etiquetas[j] || '',
      }));
    });
    innerLine.setData([...path.entries()].sort((a, b) => a[0] - b[0]).map(([time, value]) => ({ time, value })));
    candles.setMarkers(markers.sort((a, b) => a.time - b.time));
  }

  function drawProjection(proj) {
    (proj.zonas || []).forEach((z, i) => {
      const col = ZONE_COLORS[i % ZONE_COLORS.length];
      const title = `${z.onda} ${Array.isArray(z.fib) ? z.fib.join('–') : ''}`;
      priceLines.push(candles.createPriceLine({ price: z.desde, color: col, lineWidth: 1, lineStyle: 2, title }));
      if (Math.abs(z.hasta - z.desde) > 1e-9) priceLines.push(candles.createPriceLine({ price: z.hasta, color: col, lineWidth: 1, lineStyle: 2, title: '' }));
    });
    if (proj.invalidacion) {
      priceLines.push(candles.createPriceLine({ price: proj.invalidacion.precio, color: C.down, lineWidth: 2, lineStyle: 0, title: `invalida (${proj.invalidacion.regla})` }));
    }
  }

  function showScenario(i) {
    active = data.escenarios[i];
    clearOverlay();
    const pts = [{ t: toSec(active.ondas[0].desde.t), precio: active.ondas[0].desde.precio }]
      .concat(active.ondas.map(w => ({ t: toSec(w.hasta.t), precio: w.hasta.precio })));
    drawPoints(pts, active.ondas.map(w => w.onda), C.cyan, active.ondas.map(w => w.interna));
    drawProjection(active.proyeccion);
    document.querySelectorAll('.ee-sc').forEach((n, j) => n.classList.toggle('active', j === i));
    const from = Math.max(0, bars.findIndex(b => b.t >= pts[0].t) - 30);
    chart.timeScale().setVisibleLogicalRange({ from, to: bars.length + 10 });
  }

  // ---------------------------------------------------------------- scenarios
  function checksTable(checks) {
    const rows = checks.map(c => {
      const cls = c.ok === true ? 'ok' : c.ok === false ? 'bad' : 'na';
      const mark = c.ok === true ? '✓' : c.ok === false ? '✗' : '·';
      const val = c.valor !== null && c.valor !== undefined ? ` = ${c.valor}` : '';
      const zone = c.zona ? ` [${c.zona}]` : '';
      return `<tr><td class="${cls}">${mark}</td><td>${esc(c.id)}</td><td>${esc(c.tipo)}</td>
        <td title="${esc(c.regla || '')}">${esc(c.detalle)}${esc(val)}${esc(zone)}</td><td>${esc(c.cita || '')}</td></tr>`;
    }).join('');
    return `<table class="ee-checks">${rows}</table>`;
  }

  function projectionText(p) {
    const zonas = (p.zonas || []).map(z => `<b>${esc(z.onda)}</b> ${fmt(z.desde)}–${fmt(z.hasta)} <span title="${esc(z.cita || '')}">(${esc(z.regla)})</span>${z.nota ? ' · ' + esc(z.nota) : ''}`).join('<br>');
    const inv = p.invalidacion ? `<b style="color:#f0899a">Invalida</b> ${fmt(p.invalidacion.precio)} — ${esc(p.invalidacion.texto)} (${esc(p.invalidacion.regla)})` : '';
    const exp = (p.esperar || []).map(x => `→ ${esc(x)}`).join('<br>');
    return [zonas, inv, exp].filter(Boolean).join('<br>');
  }

  function renderScenarios() {
    const box = el('ee-scenarios');
    if (!data.escenarios.length) {
      box.innerHTML = 'Ningún conteo sobrevive a las reglas duras con estos pivotes. Probá otra temporalidad o marcá tu conteo.';
      return;
    }
    const hidden = data.ocultos_raros ? `<p class="flow-status" style="margin-bottom:8px">${data.ocultos_raros} conteo(s) con estructura rara ocultos (DEC-4: solo aparecen si no sobrevive nada simple).</p>` : '';
    box.innerHTML = hidden + data.escenarios.map((s, i) => {
      const waves = s.ondas.map(w => {
        const inner = w.interna ? ` <span title="${esc(w.interna.estructura)}${w.interna.alternativa ? ' (alternativa: ' + esc(w.interna.alternativa) + ')' : ''}">[${esc(w.interna.etiquetas.join('-'))} ${esc(w.interna.estructura.replace(/_/g, ' '))}]</span>` : '';
        return `<b>${esc(w.onda)}</b> ${fmt(w.hasta.precio)}${w.hasta.provisional ? '*' : ''}${w.subondas ? `<sup>${w.subondas}</sup>` : ''}${inner}`;
      }).join(' · ');
      const others = (s.otras_lecturas || []).map(o => `${esc(o.estructura.replace(/_/g, ' '))} (${esc(o.etiquetas.join('-'))}) ${o.score}`).join(' · ');
      const fails = s.checks.filter(c => c.ok === false).length;
      const tag = s.rareza ? `<span class="ee-tag ${['raro', 'no_preferido'].includes(s.rareza) ? 'raro' : ''}">${esc(s.rareza)}</span>` : '';
      return `<div class="ee-sc" data-i="${i}">
        <div class="ee-head"><span>#${i + 1} <b>${esc(s.estructura.replace(/_/g, ' '))}</b> ${esc(s.direccion_patron)}${tag}<span class="ee-tag">${s.completo ? (s.ultima_en_curso ? 'última onda abierta' : 'completo') : 'en curso'}</span><span class="ee-tag">grilla ATR×${s.grado_atr}</span></span>
          <span class="ee-score" title="0 penalidades = todo en zona común; cada onda explicada suma 1">score ${s.score}</span></div>
        <div class="ee-line">Desde ${fmt(s.ondas[0].desde.precio)} (${esc(s.ondas[0].desde.t.slice(0, 10))}): ${waves}</div>
        ${others ? `<div class="ee-line">Misma cuenta, otra lectura: ${others}</div>` : ''}
        <div class="ee-line">Próxima: <b>${esc(s.proyeccion.siguiente)}</b> ${esc(s.proyeccion.direccion || '')} · fallas blandas: ${fails}${s.origen_mayor ? ' · arranca en extremo mayor' : ''}</div>
        <div class="ee-line">${projectionText(s.proyeccion)}</div>
        <div class="ee-actions">
          <button class="cp-btn" data-act="show">Ver</button>
          <button class="cp-btn" data-act="edit">Editar</button>
          <button class="cp-btn" data-act="propose">Proponer contexto</button>
          <button class="cp-btn" data-act="checks">Reglas (${s.checks.length})</button>
        </div>
        <div class="ee-checks-box" style="display:none">${checksTable(s.checks)}</div>
      </div>`;
    }).join('');
    box.querySelectorAll('.ee-sc').forEach(card => {
      const i = Number(card.dataset.i);
      card.querySelectorAll('[data-act]').forEach(btn => btn.addEventListener('click', () => {
        const act = btn.dataset.act;
        if (act === 'show') showScenario(i);
        if (act === 'edit') editScenario(i);
        if (act === 'propose') propose(data.escenarios[i]);
        if (act === 'checks') {
          const b = card.querySelector('.ee-checks-box');
          b.style.display = b.style.display === 'none' ? 'block' : 'none';
        }
      }));
    });
    showScenario(0);
  }

  async function run() {
    const symbol = el('ee-symbol').value.trim().toUpperCase();
    const tf = el('ee-tf').value;
    el('ee-status').textContent = 'analizando…';
    try {
      data = await api(`/api/elliott/engine?symbol=${encodeURIComponent(symbol)}&tf=${tf}`);
      buildChart();
      renderScenarios();
      el('ee-status').textContent = `${data.symbol} ${data.timeframe} · ${data.velas} velas · escala ${data.escala} · cierre ${fmt(data.ultimo.close)} · fuente ${data.fuente}`;
      manualPts = [];
      renderPoints();
    } catch (e) {
      el('ee-status').textContent = 'Error: ' + e.message;
    }
  }

  // ---------------------------------------------------------------- manual count
  function labels() { return el('ee-labels').value.split(','); }

  function renderPoints() {
    const labs = labels();
    el('ee-points').innerHTML = manualPts.map((p, i) => `
      <div class="ee-pt" data-i="${i}"><span>${i === 0 ? '0' : esc(labs[i - 1] || '?')}</span>
        <input data-k="t" value="${new Date(p.t * 1000).toISOString().slice(0, 16)}">
        <input data-k="precio" value="${p.precio}">
        <button title="quitar">✕</button></div>`).join('') || '<span class="flow-status">Sin puntos.</span>';
    el('ee-points').querySelectorAll('.ee-pt').forEach(row => {
      const i = Number(row.dataset.i);
      row.querySelector('button').addEventListener('click', () => { manualPts.splice(i, 1); renderPoints(); drawManual(); });
      row.querySelectorAll('input').forEach(inp => inp.addEventListener('change', () => {
        if (inp.dataset.k === 't') manualPts[i].t = Math.floor(Date.parse(inp.value + 'Z') / 1000);
        else manualPts[i].precio = Number(inp.value);
        drawManual();
      }));
    });
  }

  function drawManual() {
    if (!chart) return;
    clearOverlay();
    if (manualPts.length) drawPoints(manualPts, labels(), C.gold);
  }

  function editScenario(i) {
    const s = data.escenarios[i];
    const key = s.ondas.map(w => w.onda).join(',');
    const opt = [...el('ee-labels').options].find(o => o.value.startsWith(key));
    if (opt) el('ee-labels').value = opt.value;
    manualPts = [{ t: toSec(s.ondas[0].desde.t), precio: s.ondas[0].desde.precio }]
      .concat(s.ondas.map(w => ({ t: toSec(w.hasta.t), precio: w.hasta.precio })));
    renderPoints();
    drawManual();
  }

  function onChartClick(param) {
    if (!el('ee-pick').checked || !param.time || !param.point) return;
    const bar = bars.find(b => b.t === param.time);
    if (!bar) return;
    const y = candles.coordinateToPrice(param.point.y);
    const precio = Math.abs(y - bar.h) <= Math.abs(y - bar.l) ? bar.h : bar.l;
    if (manualPts.length >= labels().length + 1) manualPts = [];
    manualPts.push({ t: bar.t, precio });
    manualPts.sort((a, b) => a.t - b.t);
    renderPoints();
    drawManual();
  }

  async function validate() {
    const box = el('ee-manual-result');
    if (!data) { box.textContent = 'Primero analizá un par.'; return; }
    const labs = labels().slice(0, Math.max(0, manualPts.length - 1));
    if (labs.length < 1) { box.textContent = 'Marcá al menos el origen y una onda.'; return; }
    try {
      const res = await api('/api/elliott/engine/manual', {
        method: 'POST',
        body: JSON.stringify({ symbol: data.symbol, tf: data.timeframe, labels: labs,
          points: manualPts.map(p => ({ t: new Date(p.t * 1000).toISOString(), precio: p.precio })) }),
      });
      const ok = res.validos.map(v => `<div class="ee-sc"><div class="ee-head"><span>✓ <b>${esc(v.estructura.replace(/_/g, ' '))}</b></span><span class="ee-score">score ${v.score}</span></div>
          <div class="ee-line">Estructura interna: ${res.internas.map((x, j) => `${esc(labs[j])} ${x ? esc(x.estructura.replace(/_/g, ' ')) + ' (' + x.tipo + ')' : '?'}`).join(' · ')}</div>
          <div class="ee-line">Próxima: <b>${esc(v.proyeccion.siguiente)}</b> ${esc(v.proyeccion.direccion || '')}</div>
          <div class="ee-line">${projectionText(v.proyeccion)}</div>
          <div class="ee-actions"><button class="cp-btn" data-prop="${res.validos.indexOf(v)}">Proponer contexto</button></div>
          ${checksTable(v.checks)}</div>`).join('');
      const bad = res.rechazados.map(v => {
        const why = v.checks.filter(c => c.ok === false && c.tipo === 'dura').map(c => `${c.id}: ${c.detalle}`).join(' · ');
        return `<div class="ee-line">✗ <b>${esc(v.estructura.replace(/_/g, ' '))}</b> muere por ${esc(why)}</div>`;
      }).join('');
      box.innerHTML = (ok || '<div class="ee-line">Ningún patrón acepta este conteo.</div>') + bad;
      box.querySelectorAll('[data-prop]').forEach(btn => btn.addEventListener('click', () => {
        const v = res.validos[Number(btn.dataset.prop)];
        propose({ ...v, direccion_patron: manualPts[1].precio > manualPts[0].precio ? 'alcista' : 'bajista' });
      }));
      clearOverlay();
      drawPoints(manualPts, labels(), C.gold, res.internas);
      if (res.validos[0]) drawProjection(res.validos[0].proyeccion);
    } catch (e) {
      box.textContent = 'Error: ' + e.message;
    }
  }

  // ---------------------------------------------------------------- context proposal
  async function propose(scenario) {
    const box = el('ee-proposal');
    try {
      const d = await api('/api/elliott/engine/propose', {
        method: 'POST', body: JSON.stringify({ symbol: data.symbol, tf: data.timeframe, scenario }),
      });
      const poi = d.poi || {};
      box.innerHTML = `<div class="ee-prop-grid">
          <div class="cp-field"><label>Bias</label><select id="eep-bias">${['long', 'short', 'none'].map(b => `<option ${b === d.bias ? 'selected' : ''}>${b}</option>`).join('')}</select></div>
          <div class="cp-field"><label>Invalidación</label><input id="eep-inv" value="${d.invalidation ?? ''}"></div>
          <div class="cp-field"><label>POI desde</label><input id="eep-poi-lo" value="${poi.low ?? ''}"></div>
          <div class="cp-field"><label>POI hasta</label><input id="eep-poi-hi" value="${poi.high ?? ''}"></div>
          <div class="cp-field" style="grid-column:1/3"><label>Targets (coma)</label><input id="eep-targets" value="${(d.targets || []).join(', ')}"></div>
          <div class="cp-field" style="grid-column:1/3"><label>Onda</label><input id="eep-wave" value="${esc(d.wave)}"></div>
        </div>
        <div class="ee-line">${esc(d.notes)}</div>
        <button class="cp-btn success" id="eep-apply" style="margin-top:8px">Aplicar al contexto de ${esc(d.symbol)}</button>
        <span id="eep-msg" class="flow-status" style="margin-left:8px"></span>`;
      el('eep-apply').addEventListener('click', () => applyProposal(d));
    } catch (e) {
      box.textContent = 'Error: ' + e.message;
    }
  }

  async function applyProposal(d) {
    const num = id => { const v = el(id).value.trim(); return v === '' ? null : Number(v); };
    const body = {
      bias: el('eep-bias').value, wave: el('eep-wave').value, trade_type: d.trade_type,
      invalidation: num('eep-inv'), poi_low: num('eep-poi-lo'), poi_high: num('eep-poi-hi'),
      targets: el('eep-targets').value.split(',').map(x => Number(x.trim())).filter(x => x > 0),
      notes: d.notes,
    };
    Object.keys(body).forEach(k => body[k] === null && delete body[k]);
    try {
      await api(`/api/context/${d.symbol}`, { method: 'PUT', body: JSON.stringify(body) });
      el('eep-msg').textContent = 'Aplicado. El watcher lo usa desde ahora.';
    } catch (e) {
      el('eep-msg').textContent = 'No se guardó: ' + e.message;
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    el('ee-run').addEventListener('click', run);
    el('ee-validate').addEventListener('click', validate);
    el('ee-clear').addEventListener('click', () => { manualPts = []; renderPoints(); drawManual(); el('ee-manual-result').innerHTML = ''; });
    el('ee-labels').addEventListener('change', () => { renderPoints(); drawManual(); });
    const tab = document.querySelector('.app-tab[data-view="ew-engine"]');
    if (tab) tab.addEventListener('click', () => { if (!data) run(); });
  });
})();
