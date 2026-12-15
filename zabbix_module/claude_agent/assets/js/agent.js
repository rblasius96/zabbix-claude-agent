(() => {
'use strict';

const root = document.getElementById('claude-agent');
if (!root) return;

/* ================= esqueleto ================= */
const QN = {problems: 'Problemas ativos', unavailable: 'Hosts indisponíveis', events: 'Eventos do período',
  maintenance: 'Hosts em manutenção', hosts: 'Inventário de hosts', changes: 'Minhas alterações pelo agente'};
const opt = (list, sel) => list.map(([v, t]) => `<option value="${v}"${v === sel ? ' selected' : ''}>${t}</option>`).join('');

root.innerHTML = `
<div class="ca-side">
  <button type="button" class="ca-new" data-a="new">＋ Nova conversa</button>
  <div class="ca-scroll">
    <div class="ca-sec">Consultas rápidas <span class="ca-zero" title="Vão direto ao Zabbix, sem usar o Claude">0 tokens</span></div>
    <div class="ca-qfil">
      <input data-r="qhost" placeholder="Filtrar host (opcional)">
      <select data-r="qsev" title="Severidade mínima">${opt([['0','Todas sev.'],['2','≥ Atenção'],['3','≥ Média'],['4','≥ Alta'],['5','Desastre']], '2')}</select>
      <select data-r="qhours" title="Período (eventos)">${opt([['1','1 hora'],['6','6 horas'],['24','24 horas'],['72','3 dias'],['168','7 dias']], '24')}</select>
    </div>
    ${Object.entries(QN).map(([k, v]) => `<button type="button" class="ca-qbtn" data-quick="${k}">${v}</button>`).join('')}
    <div class="ca-sec">Conversas <button type="button" class="ca-ib" data-a="clear" title="Apagar histórico deste navegador">limpar</button></div>
    <div data-r="convs"></div>
  </div>
  <div class="ca-status"><div data-r="stZ"><span class="ca-dot"></span>Zabbix…</div><div data-r="stC"><span class="ca-dot"></span>Claude…</div><div data-r="stW"></div></div>
</div>
<div class="ca-main">
  <div class="ca-head">
    <button type="button" class="ca-ib" data-a="side" title="Mostrar/ocultar menu">☰</button>
    <div class="ca-title" data-r="title">Nova conversa</div>
    <span class="ca-muted" data-r="ctx" title="Contexto enviado a cada pergunta nesta conversa"></span>
    <button type="button" class="ca-ib" data-a="export" title="Baixar conversa em Markdown">⇩ Exportar</button>
  </div>
  <div class="ca-banner" data-r="banner"><span data-r="bannerTxt"></span><button type="button" class="ca-btn sec" data-a="summarize">Resumir e começar nova</button></div>
  <div class="ca-chat" data-r="chat"><div class="ca-wrap" data-r="msgs"></div></div>
  <div class="ca-composer">
    <div class="ca-box">
      <textarea data-r="q" rows="1" placeholder="Pergunte ou peça uma alteração no Zabbix…"></textarea>
      <div class="ca-tb">
        <select data-r="model" title="Modelo">${opt([['haiku','Haiku (rápido/barato)'],['sonnet','Sonnet'],['opus','Opus (mais capaz)']], 'sonnet')}</select>
        <select data-r="effort" title="Esforço de raciocínio">${opt([['low','Esforço baixo'],['medium','Esforço médio'],['high','Esforço alto']], 'medium')}</select>
        <label class="ca-pill" data-r="concisePill" title="Respostas curtas e menos consultas"><input type="checkbox" data-r="concise">Resumido</label>
        <button type="button" class="ca-btn ca-send" data-r="send">Enviar</button>
        <button type="button" class="ca-btn ca-send ca-stop" data-r="stop">■ Parar</button>
      </div>
    </div>
    <div class="ca-hint">Enter envia · Shift+Enter quebra linha · Esc para</div>
  </div>
</div>`;

/* ================= utilidades ================= */
const el = name => root.querySelector(`[data-r="${name}"]`);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
if (window.marked) marked.use({renderer: {html(t) { return esc(typeof t === 'string' ? t : t.text); }}});
// O texto do modelo pode repetir dados vindos do Zabbix: sanitiza e não carrega imagens externas.
if (window.DOMPurify) DOMPurify.addHook('afterSanitizeAttributes', n => {
  if (n.tagName === 'A') { n.setAttribute('target', '_blank'); n.setAttribute('rel', 'noopener noreferrer'); }
});
const md = s => window.marked && window.DOMPurify
  ? DOMPurify.sanitize(marked.parse(s || ''), {ALLOW_DATA_ATTR: false,
      FORBID_TAGS: ['img','picture','source','video','audio','style','form','input','button','svg','math'],
      FORBID_ATTR: ['style','background','poster','class','id']})
  : '<pre>' + esc(s) + '</pre>';
const fmtK = n => n >= 1000 ? (n / 1000).toFixed(n >= 10000 ? 0 : 1) + 'k' : String(Math.round(n || 0));
const uid = () => Math.random().toString(16).slice(2, 10) + Date.now().toString(16);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const SEVN = {'Não classificada':0,'Informação':1,'Atenção':2,'Média':3,'Alta':4,'Desastre':5};
const CTX_WARN = 40000;

/* Chamada ao endpoint do módulo. Todos os valores vão como texto. */
async function api(op, data = {}) {
  const body = {op, _csrf_token: root.dataset.csrf};
  Object.entries(data).forEach(([k, v]) => { if (v !== null && v !== undefined) body[k] = String(v); });
  const res = await fetch('zabbix.php?action=claude.agent.api', {
    method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  let out;
  try { out = await res.json(); }
  catch (e) { throw new Error('Resposta inesperada do Zabbix (sessão expirada ou sem acesso). Recarregue a página.'); }
  // erros do próprio Zabbix (acesso negado, CSRF) vêm como {error: {title, messages}}.
  // Nos cartões de alteração, "error" é o texto da falha devolvida pela API.
  if (out.error && typeof out.error === 'object') {
    out.error = [out.error.title, ...(out.error.messages || []).map(m => m.message || m)].filter(Boolean).join(' · ');
  }
  return out;
}

/* ================= estado (histórico fica no navegador, separado por usuário) ================= */
const KEY = 'zbx_claude_' + root.dataset.user;
const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch (e) { return d; } };
let convs = load(KEY, []);
let cur = null, busy = false, jobId = null, stopWanted = false;
const settings = Object.assign({model: 'sonnet', effort: 'medium', concise: false}, load(KEY + '_cfg', {}));

function save() {
  const slim = convs.slice(0, 60).map(c => ({...c, msgs: c.msgs.map(m => m.role === 'quick' && m.rows && m.rows.length > 300
    ? {...m, rows: m.rows.slice(0, 300)} : m)}));
  for (let n = slim.length; n > 0; n = Math.floor(n / 2)) {
    try { localStorage.setItem(KEY, JSON.stringify(slim.slice(0, n))); return; } catch (e) { /* cota cheia */ }
  }
  localStorage.removeItem(KEY);
}

/* ================= sugestões ================= */
const SUG = {
  'Diagnóstico': [['Resumo do ambiente','Resuma os problemas ativos por severidade e destaque o que é mais urgente'],
    ['Causa provável','Analise o problema mais grave ativo agora: causa provável e próximos passos'],
    ['Host específico','Faça um diagnóstico completo do host ...: problemas, CPU, memória, disco e rede'],
    ['Ruído','Quais triggers mais dispararam nas últimas 24h? Há alertas oscilando (flapping)?']],
  'Capacidade': [['Discos','Quais hosts estão com disco acima de 85%?'],
    ['CPU e memória','Liste os hosts com maior uso de CPU e memória agora'],
    ['Tendência','Analise a tendência de uso de disco do host ... nas últimas 24h']],
  'Relatórios': [['Últimas 24h','Monte um relatório das últimas 24h: problemas novos, resolvidos e ainda abertos'],
    ['Por grupo','Quantos problemas ativos existem por grupo de hosts?'],
    ['Top hosts','Quais 10 hosts tiveram mais eventos de problema nos últimos 7 dias?']],
  'Alterações': [['Reconhecer','Reconheça o problema ... no host ... com o comentário "..."'],
    ['Manutenção','Crie uma manutenção de 2 horas a partir de agora para o host ...'],
    ['Ajustar trigger','Altere a severidade da trigger ... do host ... para Alta']],
};
let cat = 'Diagnóstico';
function welcome() {
  el('msgs').innerHTML = `<div class="ca-welcome"><h2>Como posso ajudar no monitoramento?</h2>
    <div class="ca-muted">Pergunte em linguagem natural. Para listas simples use as <b>Consultas rápidas</b>, sem gastar tokens.</div>
    <div class="ca-cats">${Object.keys(SUG).map(c => `<button type="button" class="ca-cat ${c === cat ? 'on' : ''}" data-c="${c}">${c}</button>`).join('')}</div>
    <div class="ca-cards">${SUG[cat].map(([t, q]) => `<button type="button" class="ca-card" data-q="${esc(q)}"><b>${esc(t)}</b><span>${esc(q)}</span></button>`).join('')}</div></div>`;
}

/* ================= conversas ================= */
function scrollEnd() { el('chat').scrollTop = el('chat').scrollHeight; }
function renderConvs() {
  el('convs').innerHTML = convs.length ? convs.map(c => `<div class="ca-conv ${cur && cur.id === c.id ? 'on' : ''}" data-id="${esc(c.id)}">
    <span title="${esc(c.title)}">${esc(c.title)}</span><button type="button" class="ca-x">✕</button></div>`).join('')
    : '<div class="ca-muted" style="padding:4px 8px">Nenhuma conversa ainda</div>';
}
function updateCtx() {
  const n = cur ? cur.lastCtx : 0;
  el('ctx').textContent = n ? `contexto ${fmtK(n)}` : '';
  el('banner').style.display = n > CTX_WARN ? 'flex' : 'none';
  if (n > CTX_WARN) el('bannerTxt').textContent = `Conversa longa: cada pergunta reenvia ~${fmtK(n)} tokens.`;
}
function newChat() { if (busy) return; cur = null; el('title').textContent = 'Nova conversa'; welcome(); renderConvs(); updateCtx(); el('q').focus(); }
function openConv(id) {
  if (busy) return;
  cur = convs.find(c => c.id === id); if (!cur) return;
  el('title').textContent = cur.title; el('msgs').innerHTML = '';
  cur.msgs.forEach(renderMsg); renderConvs(); updateCtx(); scrollEnd();
}
function ensureConv(firstQ) {
  if (cur) return cur;
  cur = {id: uid(), title: firstQ.slice(0, 60), sessionId: null, msgs: [], notes: [], lastCtx: 0};
  convs.unshift(cur); el('title').textContent = cur.title; el('msgs').innerHTML = ''; renderConvs(); return cur;
}

/* ================= mensagens ================= */
function renderMsg(m) {
  const d = document.createElement('div'); d.className = 'ca-msg ' + (m.role === 'user' ? 'user' : 'bot');
  if (m.role === 'user') d.innerHTML = `<div class="ca-bubble">${esc(m.text)}</div>`;
  else if (m.role === 'quick') d.appendChild(quickBlock(m));
  else {
    d.innerHTML = `<details class="ca-tools" ${m.tools && m.tools.length ? '' : 'hidden'}><summary>${(m.tools || []).length} consulta(s) ao Zabbix</summary>${(m.tools || []).map(t => `<div title="${esc(t)}">${esc(t)}</div>`).join('')}</details>
      <div class="ca-bubble">${m.error ? `<pre class="ca-err">${esc(m.error)}</pre>` : ''}${md(m.text)}</div><div class="ca-changes"></div><div class="ca-foot"></div>`;
    (m.changes || []).forEach(c => {
      const box = document.createElement('div'); d.querySelector('.ca-changes').appendChild(box); renderChange(box, c);
      if (c.status === 'pendente') api('change', {cid: c.id, what: 'get'}).then(x => {
        if (x.status) { Object.assign(c, x); renderChange(box, c); save(); }
      }).catch(() => {});
    });
    renderFoot(d.querySelector('.ca-foot'), m);
  }
  el('msgs').appendChild(d); return d;
}
function renderFoot(f, m) {
  const u = m.usage;
  f.innerHTML = (u ? `<span title="tokens de entrada / saída">↑ ${fmtK(u.input)} · ↓ ${fmtK(u.output)}</span><span>${((u.duration_ms || 0) / 1000).toFixed(1)}s</span>` : '')
    + (m.model ? `<span>${esc(m.model.replace('claude-', ''))}</span>` : '')
    + (m.text ? '<button type="button">⧉ Copiar</button>' : '');
  const b = f.querySelector('button');
  // navigator.clipboard só existe em HTTPS/localhost
  if (b) b.onclick = () => {
    if (!navigator.clipboard) { b.textContent = 'Copiar exige HTTPS'; return; }
    navigator.clipboard.writeText(m.text); b.textContent = '✓ Copiado';
  };
}

/* ================= cartões de alteração ================= */
const ST = {pendente: '⚠ Aguardando sua confirmação', executada: '✔ Executada', falhou: '✖ Falhou', cancelada: 'Cancelada', expirada: 'Expirada', executando: 'Executando…'};
function renderChange(box, c) {
  box.className = 'ca-change ' + c.status;
  let h = `<h3>${esc(ST[c.status] || c.status)} · <code>${esc(c.method)}</code> <span class="ca-muted">#${esc(c.id)}</span></h3><div>${esc(c.summary)}</div>
    <details${c.status === 'pendente' ? ' open' : ''}><summary class="ca-muted">Parâmetros enviados à API</summary><pre>${esc(JSON.stringify(c.params, null, 2))}</pre></details>`;
  if (c.status === 'executada') h += `<details><summary class="ca-muted">Retorno do Zabbix</summary><pre>${esc(JSON.stringify(c.result, null, 2))}</pre></details>`;
  if (c.status === 'falhou') h += `<pre class="ca-err">${esc(c.error)}</pre><div class="ca-acts"><button type="button" class="ca-btn sec fix">↻ Pedir correção ao agente</button></div>`;
  if (c.status === 'pendente') h += '<div class="ca-acts"><button type="button" class="ca-btn yes">Confirmar e executar</button><button type="button" class="ca-btn sec no">Cancelar</button></div>';
  box.innerHTML = h;
  if (c.status === 'pendente') {
    box.querySelector('.yes').onclick = () => act(box, c, 'confirm');
    box.querySelector('.no').onclick = () => act(box, c, 'cancel');
  }
  if (c.status === 'falhou') box.querySelector('.fix').onclick = () =>
    send(`A alteração #${c.id} (${c.method}) falhou. Corrija os parâmetros com base no erro e proponha novamente.`);
}
async function act(box, c, what) {
  if (what === 'confirm' && c.method.endsWith('.delete') && !confirm(`Confirma a EXCLUSÃO (${c.method})?\n\n${c.summary}`)) return;
  const conv = cur;
  box.querySelectorAll('button').forEach(b => b.disabled = true);
  let data;
  try { data = await api('change', {cid: c.id, what}); } catch (e) { data = {error: e.message}; }
  if (!data.status) { box.insertAdjacentHTML('beforeend', `<pre class="ca-err">${esc(data.error || 'Falha')}</pre>`); return; }
  Object.assign(c, data); renderChange(box, c);
  const res = data.status === 'executada' ? 'executada com sucesso. Retorno: ' + JSON.stringify(data.result)
    : data.status === 'falhou' ? 'FALHOU. Erro: ' + data.error : data.status;
  (conv.notes = conv.notes || []).push(`[Sistema] O usuário ${what === 'confirm' ? 'confirmou' : 'cancelou'} a alteração #${c.id} (${c.method}): ${res}`);
  save(); el('q').placeholder = 'Resultado registrado: será informado ao agente na próxima mensagem…';
}

/* ================= consultas rápidas (sem IA) ================= */
async function quick(name) {
  if (busy) return;
  const host = el('qhost').value.trim(), sev = el('qsev'), hours = el('qhours');
  const label = QN[name] + (host ? ` · host "${host}"` : '') + (name === 'events' ? ` · ${hours.selectedOptions[0].text}` : '')
    + (['problems', 'events'].includes(name) ? ` · ${sev.selectedOptions[0].text}` : '');
  const conv = ensureConv(label);
  const m = {role: 'quick', name, label, rows: null, error: null, ts: new Date().toLocaleString('pt-BR')};
  const d = renderMsg(m); d.querySelector('.ca-qb').innerHTML = '<div class="ca-muted" style="padding:12px">Consultando o Zabbix…</div>'; scrollEnd();
  let r;
  try { r = await api('quick', {name, min_severity: sev.value, host, hours: hours.value}); } catch (e) { r = {error: e.message}; }
  if (r.ok) m.rows = r.rows; else m.error = r.error || 'Falha na consulta';
  conv.msgs.push(m); save();
  if (d.isConnected) { d.replaceWith(renderMsg(m)); scrollEnd(); }
}
function quickBlock(m) {
  const w = document.createElement('div'); w.className = 'ca-quick';
  w.innerHTML = `<div class="ca-qh"><b>${esc(m.label)}</b><span class="ca-muted">${m.rows ? m.rows.length + ' linha(s) · ' : ''}${esc(m.ts || '')} · sem IA</span>
    <input placeholder="Filtrar…"><button type="button" class="ca-ib csv">⇩ CSV</button><button type="button" class="ca-ib ask">✨ Analisar com IA</button></div><div class="ca-qb"></div>`;
  const qb = w.querySelector('.ca-qb'); let sortK = null, sortD = 1;
  const draw = () => {
    if (m.error) { qb.innerHTML = `<pre class="ca-err" style="padding:10px">${esc(m.error)}</pre>`; return; }
    if (!m.rows) return;
    if (!m.rows.length) { qb.innerHTML = '<div class="ca-muted" style="padding:12px">Nenhum resultado</div>'; return; }
    const f = w.querySelector('input').value.toLowerCase(), cols = Object.keys(m.rows[0]);
    let rows = m.rows.filter(r => !f || cols.some(c => String(r[c] ?? '').toLowerCase().includes(f)));
    if (sortK) rows = [...rows].sort((a, b) => String(a[sortK] ?? '').localeCompare(String(b[sortK] ?? ''), 'pt', {numeric: true}) * sortD);
    qb.innerHTML = `<table class="ca-qt"><tr>${cols.map(c => `<th data-k="${esc(c)}">${esc(c)}${sortK === c ? (sortD > 0 ? ' ▲' : ' ▼') : ''}</th>`).join('')}</tr>${rows.map(r => `<tr>${cols.map(c => {
      let v = r[c]; if (typeof v === 'boolean') v = v ? '✔' : '';
      if (c === 'severidade' && SEVN[v] !== undefined) return `<td><span class="ca-sev" style="background:var(--s${SEVN[v]})">${esc(v)}</span></td>`;
      return `<td>${esc(v)}</td>`; }).join('')}</tr>`).join('')}</table>`;
  };
  w.querySelector('input').oninput = draw;
  qb.onclick = e => { const th = e.target.closest('th'); if (th) { sortD = sortK === th.dataset.k ? -sortD : 1; sortK = th.dataset.k; draw(); } };
  w.querySelector('.csv').onclick = () => {
    if (!m.rows || !m.rows.length) return;
    const cols = Object.keys(m.rows[0]);
    // o apóstrofo impede que o Excel execute como fórmula um nome de host/problema
    const cell = v => `"${String(v ?? '').replace(/^[=+\-@\t\r]/, "'$&").replace(/"/g, '""')}"`;
    dl('﻿' + [cols.join(';'), ...m.rows.map(r => cols.map(c => cell(r[c])).join(';'))].join('\r\n'), `${m.name}.csv`, 'text/csv');
  };
  w.querySelector('.ask').onclick = () => { el('q').value = `Analise: ${m.label}. Destaque o que é mais crítico, padrões e próximos passos.`; autosize(); el('q').focus(); };
  draw(); return w;
}

/* ================= conversa com o Claude (início + polling) ================= */
function autosize() { const t = el('q'); t.style.height = 'auto'; t.style.height = Math.min(180, t.scrollHeight) + 'px'; }
function setBusy(b) { busy = b; el('send').style.display = b ? 'none' : ''; el('stop').style.display = b ? 'inline-block' : 'none'; }
function stop() { stopWanted = true; if (jobId) api('stop', {job_id: jobId}).catch(() => {}); }

async function send(override) {
  const q = (typeof override === 'string' ? override : el('q').value).trim();
  if (!q || busy) return;
  el('q').value = ''; autosize(); el('q').placeholder = 'Pergunte ou peça uma alteração no Zabbix…';
  const c = ensureConv(q);
  const um = {role: 'user', text: q}; c.msgs.push(um); renderMsg(um);
  const m = {role: 'bot', text: '', tools: [], changes: [], usage: null, model: null};
  const d = renderMsg(m), bub = d.querySelector('.ca-bubble'), tools = d.querySelector('.ca-tools'), chg = d.querySelector('.ca-changes');
  bub.innerHTML = '<span class="ca-muted ca-typing">Pensando</span>'; scrollEnd();
  const notes = c.notes || [];
  const message = (notes.length ? notes.join('\n') + '\n\n' : '') + q; c.notes = [];
  stopWanted = false; jobId = null; setBusy(true);

  const handle = ev => {
    if (ev.type === 'session') { c.sessionId = ev.session_id; m.model = ev.model; }
    else if (ev.type === 'delta') { m.text += ev.text; }
    else if (ev.type === 'tool') {
      const t = `${ev.name}(${JSON.stringify(ev.input)})`; m.tools.push(t); tools.hidden = false;
      tools.querySelector('summary').textContent = `${m.tools.length} consulta(s) ao Zabbix`;
      tools.insertAdjacentHTML('beforeend', `<div title="${esc(t)}">${esc(t)}</div>`);
      if (!m.text) bub.innerHTML = `<span class="ca-muted ca-typing">Consultando ${esc(ev.name)}</span>`; else m.text += '\n\n';
    }
    else if (ev.type === 'pending') { m.changes.push(ev.change); const box = document.createElement('div'); chg.appendChild(box); renderChange(box, ev.change); }
    else if (ev.type === 'tool_error') m.tools.push('✖ ' + ev.text);
    else if (ev.type === 'done') {
      c.sessionId = ev.session_id || c.sessionId; if (!m.text && ev.result) m.text = ev.result;
      if (ev.is_error) m.error = ev.result || 'Erro';
      m.usage = ev.usage; if (ev.usage) c.lastCtx = ev.usage.input / Math.max(1, ev.usage.turns || 1);
    }
    else if (ev.type === 'stopped') m.text += (m.text ? '\n\n' : '') + '_⏹ Interrompido pelo usuário._';
    else if (ev.type === 'error') m.error = ev.text;
  };

  try {
    const start = await api('chat', {message, session_id: c.sessionId, model: settings.model, effort: settings.effort, concise: settings.concise ? '1' : '0'});
    if (!start.job_id) { c.notes = notes; throw new Error(start.error || 'Não foi possível iniciar a conversa'); }
    jobId = start.job_id;
    if (stopWanted) stop();
    let since = 0, failures = 0;
    for (;;) {
      await sleep(700);
      let r;
      try { r = await api('poll', {job_id: jobId, since}); } catch (e) { r = {error: e.message}; }
      if (!r.events) { if (++failures >= 5) throw new Error(r.error || 'Perdi contato com o serviço'); continue; }
      failures = 0; since = r.next;
      const stick = el('chat').scrollHeight - el('chat').scrollTop - el('chat').clientHeight < 200;
      r.events.forEach(handle);
      if (r.events.some(e => e.type === 'delta')) { bub.innerHTML = md(m.text); bub.classList.add('ca-typing'); }
      if (r.events.length && stick) scrollEnd();
      if (r.done) break;
    }
  } catch (err) { m.error = err.message || String(err); }
  bub.classList.remove('ca-typing');
  bub.innerHTML = (m.error ? `<pre class="ca-err">${esc(m.error)}</pre>` : '') + md(m.text || (m.error ? '' : '(sem resposta)'));
  renderFoot(d.querySelector('.ca-foot'), m);
  c.msgs.push(m); convs = [c, ...convs.filter(x => x.id !== c.id)]; save(); renderConvs(); updateCtx();
  setBusy(false); jobId = null; el('q').focus();
}

async function summarizeAndNew() {
  if (!cur || busy) return;
  const old = cur;
  await send('Resuma esta conversa em até 12 linhas para continuar em uma nova sessão: fatos do ambiente descobertos (hosts, IDs, valores), decisões, alterações e pendências. Sem consultar o Zabbix.');
  const last = old.msgs[old.msgs.length - 1];
  if (!last || !last.text || last.error) return;
  cur = null;
  const c = ensureConv('↪ ' + old.title.replace(/^↪ /, ''));
  c.notes = ['[Sistema] Contexto resumido da conversa anterior:\n' + last.text];
  const info = {role: 'bot', text: '**Nova conversa iniciada com o resumo da anterior.**\n\n' + last.text, tools: [], changes: []};
  c.msgs.push(info); el('msgs').innerHTML = ''; renderMsg(info); save(); renderConvs(); updateCtx();
}

function dl(content, name, type) {
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([content], {type})); a.download = name; a.click();
}
function exportMd() {
  if (!cur) return;
  const out = [`# ${cur.title}`, ''];
  cur.msgs.forEach(m => {
    if (m.role === 'user') out.push(`## ${m.text}`, '');
    else if (m.role === 'quick') {
      out.push(`## ${m.label}`, '');
      if (m.rows && m.rows.length) {
        const c = Object.keys(m.rows[0]);
        out.push('|' + c.join('|') + '|', '|' + c.map(() => '---').join('|') + '|',
          ...m.rows.map(r => '|' + c.map(k => String(r[k] ?? '').replace(/\|/g, '/')).join('|') + '|'), '');
      }
    }
    else {
      out.push(m.text || '', '');
      (m.changes || []).forEach(c => out.push(`> Alteração #${c.id} \`${c.method}\`: **${c.status}** — ${c.summary}`, ''));
    }
  });
  dl(out.join('\n'), cur.title.replace(/[^\w\- ]+/g, '').slice(0, 40) + '.md', 'text/markdown');
}

/* ================= eventos da tela ================= */
const ACTIONS = {
  new: newChat,
  side: () => root.classList.toggle('ca-nosb'),
  clear: () => { if (!busy && confirm('Apagar o histórico de conversas deste navegador?')) { convs = []; save(); newChat(); } },
  export: exportMd,
  summarize: summarizeAndNew,
};
root.addEventListener('click', e => {
  const a = e.target.closest('[data-a]'); if (a) { ACTIONS[a.dataset.a]?.(); return; }
  const qb = e.target.closest('[data-quick]'); if (qb) { quick(qb.dataset.quick); return; }
  const cc = e.target.closest('.ca-cat'); if (cc) { cat = cc.dataset.c; welcome(); return; }
  const card = e.target.closest('.ca-card');
  if (card) {
    const q = el('q'); q.value = card.dataset.q; autosize(); q.focus();
    const i = q.value.indexOf('...'); if (i >= 0) q.setSelectionRange(i, i + 3);
    return;
  }
  const conv = e.target.closest('.ca-conv');
  if (conv) {
    if (!e.target.closest('.ca-x')) { openConv(conv.dataset.id); return; }
    if (busy) return;
    convs = convs.filter(c => c.id !== conv.dataset.id); save();
    if (cur && cur.id === conv.dataset.id) newChat(); else renderConvs();
  }
});
el('send').onclick = () => send();
el('stop').onclick = stop;
el('q').addEventListener('input', autosize);
el('q').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });
root.addEventListener('keydown', e => { if (e.key === 'Escape' && busy) stop(); });

function applySettings() {
  el('model').value = settings.model; el('effort').value = settings.effort; el('concise').checked = settings.concise;
  el('concisePill').classList.toggle('on', settings.concise);
}
['model', 'effort', 'concise'].forEach(k => el(k).onchange = e => {
  settings[k] = k === 'concise' ? e.target.checked : e.target.value;
  localStorage.setItem(KEY + '_cfg', JSON.stringify(settings)); applySettings();
});

/* ocupa o que sobra da janela abaixo do cabeçalho do Zabbix */
function fit() { root.style.height = Math.max(420, window.innerHeight - root.getBoundingClientRect().top - 40) + 'px'; }
window.addEventListener('resize', fit);

fit(); applySettings(); renderConvs(); welcome(); updateCtx();

api('status').then(s => {
  if (s.error) { el('stZ').innerHTML = `<span class="ca-dot bad"></span>${esc(s.error)}`; el('stC').textContent = ''; return; }
  el('stZ').innerHTML = `<span class="ca-dot ${s.zabbix_version ? 'ok' : 'bad'}"></span>${s.zabbix_version ? 'API ' + esc(s.zabbix_version) : 'API sem acesso: ' + esc(s.zabbix_error)}`;
  el('stC').innerHTML = `<span class="ca-dot ${s.claude_version ? 'ok' : 'bad'}"></span>${esc(s.claude_version || 'Claude CLI indisponível')}`;
  el('stW').textContent = s.write_enabled ? '✎ Alterações habilitadas (com confirmação)' : '🔒 Somente leitura';
}).catch(err => { el('stZ').textContent = err.message; });
})();
