"use strict";
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const eur = v => Number(v).toLocaleString("pt-PT", {style: "currency", currency: "EUR"});
const dt = v => v ? new Date(v).toLocaleString("pt-PT", {dateStyle: "short", timeStyle: "short"}) : "—";
let ME = null, CAT = null, REV = null, PID = null, POLL = null;

const ESTADOS = {
  em_preparacao: ["Em preparação", ""], aguarda_design: ["Aguarda Design", "warn"], aguarda_cliente: ["Aguarda cliente", ""],
  a_codificar: ["A codificar", "warn"], aguarda_validacao_sku: ["Aguarda validação SKU", "warn"],
  a_registar_sage: ["Pronta a faturar", "ok"], erro_sage: ["Erro Sage", "bad"], registada: ["Registada", "ok"],
  em_producao: ["Em produção", "ok"], cancelada: ["Cancelada", "mut"]};
const ORDEM = ["em_preparacao", "aguarda_design", "aguarda_cliente", "a_codificar", "aguarda_validacao_sku", "em_producao", "a_registar_sage", "registada"];
const CANCELAVEL = ORDEM.slice(0, 6);      // ADR-0006: até em produção (a encomenda suspende-se); pronta a faturar, já não
const VERSAO = {rascunho: ["Rascunho", "mut"], pendente: ["Pendente", "warn"], aprovada: ["Aprovada", "ok"], nao_aprovada: ["Não aprovada", "bad"], substituida: ["Substituída", "mut"], desistida: ["Abandonada", "mut"]};
const TAREFA = {pedida: ["À espera do Design", "warn"], entregue: ["Maquete entregue", "ok"]};
const pill = (e, m = ESTADOS) => { const [t, c] = m[e] || [e, ""]; return `<span class="pill ${c}">${esc(t)}</span>`; };

async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {
    method: opts.method || "GET",
    headers: {"Content-Type": "application/json", "X-Requested-With": "lacatoni", ...(ME ? {"X-Utilizador": ME.id} : {})},
    body: opts.body ? JSON.stringify(opts.body) : undefined});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Error((j.erro || (j.detail && JSON.stringify(j.detail)) || r.statusText) + (j.id_pedido ? ` (pedido ${j.id_pedido})` : ""));
    e.status = r.status; throw e;
  }
  return j;
}
function toast(msg, err) {      // #toast é uma região viva (role=status): o leitor de ecrã anuncia o texto
  const t = $("#toast"); t.textContent = msg; t.className = err ? "err" : "";
  clearTimeout(toast.t); toast.t = setTimeout(() => { t.textContent = ""; }, err ? 6000 : 2600);
}
async function agir(fn, ok) {
  try { const r = await fn(); if (ok) toast(ok); return r; }
  catch (e) { toast(e.message, true); if (e.status === 409 && /alterada entretanto/.test(e.message) && PID) { fechar(); proposta(PID); } throw e; }
}
// PE-610: o modal é um diálogo (role=dialog no index.html). Prende o foco, fecha com Esc e devolve o foco a quem o abriu.
const FOCAVEIS = 'a[href],button:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';
const focaveis = r => $$(FOCAVEIS, r).filter(x => !x.closest("[hidden]"));
let ABRIU = null;
function modal(html, onReady) {
  const d = $("#dialog");
  if ($("#modal").hidden) ABRIU = document.activeElement;
  d.innerHTML = html;
  const titulo = $("h2", d);
  if (titulo) { titulo.id = "dialog-titulo"; d.setAttribute("aria-labelledby", "dialog-titulo"); } else d.removeAttribute("aria-labelledby");
  $("#modal").hidden = false;
  if (onReady) onReady(d);
  if (!d.contains(document.activeElement)) (focaveis(d)[0] || d).focus();
}
const fechar = () => {
  if ($("#modal").hidden) return;
  $("#modal").hidden = true;
  const a = ABRIU; ABRIU = null;
  if (a && document.contains(a)) a.focus();
};
document.addEventListener("keydown", e => {
  if ($("#modal").hidden) return;
  if (e.key === "Escape") { e.preventDefault(); fechar(); return; }
  if (e.key !== "Tab") return;
  const f = focaveis($("#dialog")), i = f.indexOf(document.activeElement);
  if (!f.length) { e.preventDefault(); return; }
  if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
  else if (!e.shiftKey && (i === -1 || i === f.length - 1)) { e.preventDefault(); f[0].focus(); }
});
// PE-610: as linhas clicáveis têm uma ligação (teclado e leitor de ecrã); o clique no resto da linha leva ao mesmo sítio
const linhasLigacao = base => $$("tr.link").forEach(r => { r.onclick = e => { if (!e.target.closest("a, button, input, select")) location.hash = base + r.dataset.id; }; });
// PE-610: separadores (.tabs > .tab) como tablist: setas, Home e End mudam de separador; o foco segue-o, mesmo
// quando a página é desenhada de novo. `ativar(tab)` faz o resto.
let FOCO_TAB = false;
function separadores(raiz, ativar) {
  $$(".tabs", raiz).forEach(lista => {
    const ts = $$(".tab", lista);
    lista.setAttribute("role", "tablist");
    const escolher = t => {
      ts.forEach(x => { const on = x === t; x.classList.toggle("on", on); x.setAttribute("aria-selected", String(on)); x.tabIndex = on ? 0 : -1; });
      ativar(t);
    };
    ts.forEach(t => {
      const on = t.classList.contains("on");
      t.setAttribute("role", "tab"); t.setAttribute("aria-selected", String(on)); t.tabIndex = on ? 0 : -1;
      t.onclick = () => escolher(t);
      t.onkeydown = e => {
        const i = ts.indexOf(t), n = ts.length;
        const j = {ArrowRight: (i + 1) % n, ArrowLeft: (i - 1 + n) % n, Home: 0, End: n - 1}[e.key];
        if (j !== undefined) { e.preventDefault(); FOCO_TAB = true; ts[j].focus(); escolher(ts[j]); }
        else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); escolher(t); }
      };
    });
    if (ts.length && !ts.some(t => t.tabIndex === 0)) ts[0].tabIndex = 0;
    if (FOCO_TAB) { const on = ts.find(t => t.classList.contains("on")); if (on && document.activeElement !== on) { on.focus(); FOCO_TAB = false; } }
  });
}
$("#modal").addEventListener("mousedown", e => { if (e.target.id === "modal") fechar(); });
$("#modal").addEventListener("click", e => { if (e.target.closest("[data-fechar]")) fechar(); });   // sem onclick no HTML: a política de segurança (CSP) recusa-o
const pode = a => ME.pode.includes(a), papel = p => ME.papeis.includes(p);
const optCat = (k, vazio) => (vazio ? '<option value="">—</option>' : "") + CAT[k].map(c => `<option value="${esc(c.codigo)}">${esc(c.codigo)} · ${esc(c.nome)}</option>`).join("");

// ------------------------------------------------------------ sessão
// PE-008 / ADR-0005: login próprio; a administração confirma com a app autenticadora.
const erroLogin = e => { $("#erro-login").textContent = e.message; };
function ecraLogin(html) {
  $("#login").hidden = false; $("#shell").hidden = true;
  $("#login").innerHTML = `<header class="marca">${$(".brand .logo").outerHTML}<h1>Pré-encomenda</h1></header>${html}`;
}
async function entrar() {
  const convite = location.hash.match(/^#\/definir\/([\w-]+)$/);
  if (convite) return definirSenha(convite[1]);
  const id = localStorage.getItem("uid");
  ME = id ? {id} : null;                       // sem uid, vale a sessão do login (cookie)
  try { ME = await api("/me"); return arrancar(); } catch { localStorage.removeItem("uid"); ME = null; }
  let como = {dev: false}, us = [];
  try { como = await api("/auth/estado"); if (como.dev) us = await api("/dev/utilizadores"); } catch { /* o formulário chega */ }
  ecraLogin(`<form id="fl" class="card" style="max-width:380px">
      <div class="f"><label for="le">Email</label><input id="le" type="email" autocomplete="username" required></div>
      <div class="f"><label for="ls">Palavra-passe</label><input id="ls" type="password" autocomplete="current-password" required></div>
      <button class="btn p" id="entrar">Entrar</button>
      <p id="erro-login" class="small" style="color:var(--bad)" role="alert"></p>
      <p class="small mut">Esqueceste-te da palavra-passe? Pede um link novo à administração.</p></form>
    ${como.dev ? `<p class="sub">Ambiente de desenvolvimento: também podes escolher com quem entrar.</p>
    <div class="users">${us.map(u => `<button class="user" data-id="${u.id}"><b>${esc(u.nome)}</b>
    <div class="mut small">${esc(u.papeis.join(", ") || "sem papel")}</div></button>`).join("") ||
    '<p class="empty">Sem utilizadores. Corre o seed (scripts/seed_demo.py).</p>'}</div>` : ""}`);
  $$(".user").forEach(b => b.onclick = () => { localStorage.setItem("uid", b.dataset.id); entrar(); });
  $("#fl").onsubmit = async ev => {
    ev.preventDefault();
    try {
      const r = await api("/auth/entrar", {method: "POST", body: {email: $("#le").value, senha: $("#ls").value}});
      return r.segundo_fator ? segundoFator(r) : entrar();
    } catch (e) { erroLogin(e); }
  };
}
function segundoFator(r) {
  ecraLogin(`<form id="f2" class="card" style="max-width:460px">
    ${r.configurar ? `<h2>Configura a app autenticadora</h2>
      <p class="small">Quem administra a app confirma a entrada com um código do telemóvel. Instala o Google Authenticator ou o Microsoft Authenticator,
      escolhe <b>adicionar conta</b> e <b>ler código QR</b>, e aponta a câmara para este código:</p>
      ${r.qr && /^data:image\/svg\+xml;base64,/.test(r.qr) ? `<img id="qr" src="${esc(r.qr)}" alt="Código QR da app autenticadora" width="200" height="200" style="background:#fff;padding:8px;border-radius:6px">` : ""}
      <p class="small">Sem câmara? Escolhe <b>introduzir chave</b> e escreve esta (ou toca <a href="${esc(r.uri)}">aqui</a>, no telemóvel):</p>
      <p class="mono" id="segredo" style="font-size:16px;letter-spacing:.05em">${esc(r.segredo.match(/.{1,4}/g).join(" "))}</p>`
      : '<h2>Código de confirmação</h2><p class="small">Escreve o código de 6 dígitos da app autenticadora, ou um dos códigos de recuperação.</p>'}
    <div class="f"><label for="codigo">Código</label><input id="codigo" inputmode="numeric" autocomplete="one-time-code" required maxlength="12"></div>
    <button class="btn p" id="confirmar">Confirmar</button>
    <p id="erro-login" class="small" style="color:var(--bad)" role="alert"></p></form>`);
  $("#codigo").focus();
  $("#f2").onsubmit = async ev => {
    ev.preventDefault();
    try {
      const c = await api("/auth/segundo-fator", {method: "POST", body: {desafio: r.desafio, codigo: $("#codigo").value}});
      if (!c.codigos_recuperacao) return entrar();
      ecraLogin(`<div class="card" style="max-width:460px"><h2>Códigos de recuperação</h2>
        <p class="small">Guarda-os num sítio seguro, fora do telemóvel. Se o perderes, cada código serve uma vez para entrar. Não voltam a aparecer.</p>
        <ol id="recuperacao" class="mono">${c.codigos_recuperacao.map(x => `<li>${esc(x)}</li>`).join("")}</ol>
        <button class="btn p" id="continuar">Já os guardei</button></div>`);
      $("#continuar").onclick = () => entrar();
    } catch (e) { erroLogin(e); }
  };
}
function definirSenha(token) {
  ecraLogin(`<form id="fd" class="card" style="max-width:440px"><h2>Definir a palavra-passe</h2>
    <p class="small mut">Usa uma frase com pelo menos 12 caracteres, por exemplo três ou quatro palavras. Não uses o teu nome, o email nem o nome da empresa.</p>
    <div class="f"><label for="ns">Nova palavra-passe</label><input id="ns" type="password" autocomplete="new-password" minlength="12" required></div>
    <div class="f"><label for="ns2">Repete a palavra-passe</label><input id="ns2" type="password" autocomplete="new-password" required></div>
    <button class="btn p" id="definir">Gravar</button>
    <p id="erro-login" class="small" style="color:var(--bad)" role="alert"></p></form>`);
  $("#fd").onsubmit = async ev => {
    ev.preventDefault();
    if ($("#ns").value !== $("#ns2").value) return erroLogin(new Error("As duas palavras-passe não são iguais."));
    try {
      await api("/auth/definir-senha", {method: "POST", body: {token, senha: $("#ns").value}});
      history.replaceState(null, "", "/");                  // o link já não serve: sai da barra de endereço
      ecraLogin('<div class="card" style="max-width:440px"><p id="feito">Palavra-passe gravada. Já podes entrar.</p><button class="btn p" id="ir">Entrar</button></div>');
      $("#ir").onclick = () => entrar();
    } catch (e) { erroLogin(e); }
  };
}
async function arrancar() {
  $("#login").hidden = true; $("#shell").hidden = false;
  CAT = await api("/catalogos");
  const nav = [["#/propostas", "Propostas", () => pode("ver_proposta")], ["#/triagem", "Triagem", () => pode("editar_proposta")], ["#/pedidos", "Pedidos", () => pode("ver_pedidos") && ME.pedidos], ["#/sugestoes", "Sugestões", () => ME.sugestoes], ["#/pipeline", "Pipeline", () => pode("ver_proposta")], ["#/artigos", "Artigos", () => pode("editar_proposta")],
    ["#/design", "Design", () => pode("gerir_tarefa_design") || pode("editar_proposta")], ["#/skus", "SKUs a validar", () => pode("validar_sku")], ["#/producao", "Produção", () => pode("ver_producao")],
    ["#/precos", "Preços", () => pode("gerir_precos")], ["#/catalogos", "Catálogos", () => pode("gerir_catalogos")], ["#/clientes", "Clientes", () => pode("gerir_catalogos")], ["#/alertas", "Alertas", () => pode("ver_auditoria")], ["#/sage", "Sage", () => pode("gerir_bridge")], ["#/utilizadores", "Utilizadores", () => pode("gerir_utilizadores")], ["#/arranque", "Arranque", () => pode("gerir_adocao")], ["#/kpis", "KPIs", () => pode("ver_kpis")], ["#/notificacoes", "Notificações", () => true], ["#/ajuda", "Ajuda", () => true]];
  $("#nav").innerHTML = nav.filter(n => n[2]()).map(n => `<a href="${n[0]}" data-h="${n[0]}">${n[1]}</a>`).join("");
  $("#me").innerHTML = `<b>${esc(ME.nome)}</b><small>${esc(ME.papeis.join(", "))}</small><a href="#" id="sair" class="small">Terminar sessão</a>`;
  $("#sair").onclick = async e => { e.preventDefault(); localStorage.removeItem("uid");
    try { await api("/auth/sair", {method: "POST"}); } finally { location.href = "/"; } };
  rota();
}
window.addEventListener("hashchange", () => { if (/^#\/definir\//.test(location.hash)) entrar(); else if (ME && ME.nome) rota(); });

// ------------------------------------------------------------ router
const rotas = [[/^#\/propostas\/(\d+)$/, p => proposta(+p[1])], [/^#\/propostas$/, () => listaPropostas()], [/^#\/artigos$/, () => artigos()],
  [/^#\/design$/, () => design()], [/^#\/skus$/, () => skus()], [/^#\/precos$/, () => precos()], [/^#\/kpis$/, () => kpis()],
  [/^#\/notificacoes$/, () => notificacoes()], [/^#\/pipeline$/, () => pipeline()], [/^#\/catalogos$/, () => catalogosAdmin()],
  [/^#\/clientes$/, () => clientesPrefixos()], [/^#\/alertas$/, () => alertasPagina()], [/^#\/utilizadores$/, () => utilizadores()], [/^#\/triagem$/, () => triagem()],
  [/^#\/sugestoes$/, () => sugestoes()], [/^#\/sugestoes\/(\d+)$/, p => sugestao(+p[1])],
  [/^#\/pedidos$/, () => pedidos()], [/^#\/pedidos\/(\d+)$/, p => pedido(+p[1])],
  [/^#\/sage$/, () => sagePagina()], [/^#\/arranque$/, () => arranque()], [/^#\/ajuda$/, () => ajuda()], [/^#\/producao$/, () => producaoPagina()], [/^#\/producao\/(\d+)$/, p => ordemProducao(+p[1])]];
let ROTA = 0, MOSTRADA = 0;
async function rota() {
  clearInterval(POLL);
  const vez = ++ROTA;
  const inicio = pode("ver_proposta") ? "#/propostas" : pode("ver_producao") ? "#/producao" : "#/notificacoes";
  const h = location.hash || inicio;
  $$("#nav a").forEach(a => a.classList.toggle("on", h.startsWith(a.dataset.h)));
  for (const [re, fn] of rotas) {
    const m = h.match(re);
    if (!m) continue;
    try { await fn(m); } catch (e) { if (vez === ROTA) $("#main").innerHTML = `<div class="card empty">${esc(e.message)}</div>`; }
    if (vez === ROTA) MOSTRADA = vez;
    else if (MOSTRADA === ROTA) rota();      // chegou tarde e escreveu por cima da página atual: mostra-a outra vez
    return;
  }
  location.hash = inicio;
}

// ------------------------------------------------------------ propostas
const FILTRO = {estado: "", q: ""};
async function listaPropostas() {
  const ps = await api(`/propostas?estado=${encodeURIComponent(FILTRO.estado)}&q=${encodeURIComponent(FILTRO.q)}`);
  $("#main").innerHTML = `<div class="top"><div><h1>Propostas</h1><p class="sub">${papel("comercial") ? "As tuas propostas" : "Todas as propostas"} e o estado em que estão.</p></div>
    ${pode("criar_proposta") ? '<button class="btn p" id="nova">+ Nova proposta</button>' : ""}</div>
    <div class="card"><div class="row" style="margin-bottom:10px"><input id="q" placeholder="Pesquisar nº ou cliente…" value="${esc(FILTRO.q)}" style="max-width:260px">
    <select id="fe" style="max-width:220px"><option value="">Todos os estados</option>${Object.entries(ESTADOS).map(([k, v]) => `<option value="${k}" ${FILTRO.estado === k ? "selected" : ""}>${v[0]}</option>`).join("")}</select></div>
    ${ps.length ? `<table><tr><th>Proposta</th><th>Cliente</th><th>Estado</th><th>Versão</th><th class="num">Total</th><th>Comercial</th><th>Criada</th></tr>
    ${ps.map(p => `<tr class="link" data-id="${p.id}"><td class="mono"><a href="#/propostas/${p.id}">${esc(p.numero)}</a></td><td>${esc(p.cliente)}</td><td>${pill(p.estado)}</td><td>v${p.versao ?? "—"}</td><td class="num">${eur(p.total)}</td><td>${esc(p.comercial)}</td><td class="mut">${dt(p.criada_em)}</td></tr>`).join("")}</table>`
      : '<div class="empty">Nenhuma proposta.</div>'}${ps.length >= 300 ? '<p class="small mut">Só aparecem as 300 mais recentes. Pesquisa ou filtra para veres as outras.</p>' : ""}</div>`;
  linhasLigacao("#/propostas/");
  $("#q").onchange = e => { FILTRO.q = e.target.value; listaPropostas(); };
  $("#fe").onchange = e => { FILTRO.estado = e.target.value; listaPropostas(); };
  if ($("#nova")) $("#nova").onclick = novaProposta;
}
async function novaProposta() {
  const cs = await api("/clientes");
  modal(`<h2>Nova proposta</h2><div class="f"><label>Cliente</label><select id="cli">${cs.map(c => `<option value="${c.id}">${esc(c.nome)}${c.codigo_sage ? "" : " (sem código Sage)"}</option>`).join("")}</select></div>
    <div class="row"><button class="btn p" id="ok">Criar</button><button class="btn" data-fechar>Cancelar</button></div>`,
  d => { $("#ok", d).onclick = async () => {
    const r = await agir(() => api("/propostas", {method: "POST", body: {cliente_id: +$("#cli", d).value}}), "Proposta criada");
    fechar(); location.hash = "#/propostas/" + r.id; }; });
}

function linhaHtml(l, edita) {
  const artigo = l.sku ? `<span class="mono">${esc(l.sku)}</span>`
    : `<b>Artigo novo</b>: ${esc(l.artigo_novo)}${l.sku_gerado ? `<br><span class="mono small">${esc(l.sku_gerado)}</span>` : ""}${l.sku_validacao === "rejeitado" ? ` <span class="pill bad">rejeitado</span><div class="small">${esc(l.sku_tipo_erro)}: ${esc(l.sku_motivo)}</div>` : ""}`;
  const pers = l.personalizacoes.length ? `<div class="small mut">${l.personalizacoes.map(p => esc(p.codigo + ": " + p.valor)).join(" · ")}</div>` : "";
  const preco = edita ? `<a href="#" class="ep" data-l="${l.id}">${eur(l.preco_unit)}</a>` : eur(l.preco_unit);
  const tag = l.preco_editado ? ' <span class="pill warn" title="preço editado à mão">editado</span>' : l.preco_tabela ? ' <span class="pill mut" title="preço de tabela">tabela</span>' : "";
  const acoes = edita ? `<td class="num nowrap"><button class="btn s" data-el="${l.id}" title="Editar linha">✎</button> <button class="btn s d" data-rl="${l.id}" title="Remover linha">×</button></td>` : "";
  return `<tr><td>${artigo}${pers}</td><td>${esc(l.cor)}</td><td>${esc(l.tamanho)}</td><td class="num">${l.qtd}</td><td class="num">${preco}${tag}</td><td class="num">${eur(l.qtd * l.preco_unit)}</td>${acoes}</tr>`;
}
const CAMPO = {qtd: "quantidade", preco_unit: "preço", personalizacoes: "personalizações", sku_id: "SKU"};
function diffHtml(df) {
  if (!df || df.vazio) return "";
  const a = df.acrescentadas.map(x => `<div class="diffa">+ ${esc(x.cor)} ${esc(x.tamanho)} × ${x.qtd}</div>`).join("");
  const r = df.removidas.map(x => `<div class="diffr">− ${esc(x.cor)} ${esc(x.tamanho)} × ${x.qtd}</div>`).join("");
  const c = df.alteradas.map(x => `<div class="diffc">~ ${esc(x.linha)}: ${Object.entries(x.campos).map(([k, [p, q]]) => `${esc(CAMPO[k] || k)}: ${esc(p)} → ${esc(q)}`).join("; ")}</div>`).join("");
  return `<div class="card"><h2>O que mudou face à versão anterior</h2>${a}${r}${c}</div>`;
}
function designHtml(d, edita) {
  const pendentes = edita ? d.linhas.filter(l => l.pedido_artigo_id && !d.tarefas.some(t => t.pedido_artigo_id === l.pedido_artigo_id)) : [];
  if (!d.tarefas.length && !pendentes.length) return "";
  const ts = d.tarefas.map(t => `<div style="margin-bottom:10px"><b>${esc(t.artigo)}</b> ${pill(t.estado, TAREFA)}
    <div class="small mut briefing">${esc(t.briefing)}</div>${t.maquetes.map(m => `<a class="small dl" href="#" data-h="${m.hash}" data-n="${esc(m.nome)}">maquete ${m.n}: ${esc(m.nome)}</a>`).join(" · ")}
    ${d.e_dono && !d.cancelada ? `<div class="row" style="margin-top:4px">${t.estado === "entregue" ? `<button class="btn s" data-alt="${t.id}">Pedir alteração</button>` : ""}
    ${edita && d.linhas.some(l => l.pedido_artigo_id === t.pedido_artigo_id) ? `<button class="btn s" data-troca="${t.id}">Trocar artigo</button>` : ""}
    <button class="btn s d" data-cancela="${t.id}">Cancelar pedido</button></div>` : ""}</div>`).join("");
  const ps = pendentes.map(l => `<button class="btn s" data-tarefa="${l.pedido_artigo_id}">Pedir maquete: ${esc(l.artigo_novo)}</button>`).join(" ");
  return `<div class="card"><h2>Design</h2>${ts}${ps}</div>`;
}

// PE-115: artigos da versão aprovada que o comercial tem de corrigir (rejeitados, ou ainda sem SKU)
function artigosACorrigir(d) {
  const artigos = new Map();
  for (const l of d.linhas) {
    if (!l.pedido_artigo_id) continue;
    if (l.sku_validacao === "rejeitado" || !l.sku_gerado) artigos.set(l.pedido_artigo_id, l);
  }
  return [...artigos.values()];
}
function corrigirDialog(id, vid, l) {
  modal(`<h2>Corrigir artigo</h2><p class="sub">${esc(l.artigo_novo)}. Os SKUs rejeitados ficam anulados e geras outros. Se o erro é na cor ou no tamanho, cria antes uma nova versão.</p>
    <div class="row"><div class="f"><label>Prefixo XX</label><select id="cx">${optCat("prefixo", 1)}</select></div><div class="f"><label>Molde</label><select id="co">${optCat("molde", 1)}</select></div><div class="f"><label>Malha</label><select id="cm">${optCat("malha", 1)}</select></div></div>
    <p class="small mut">Vazio = fica como está (o prefixo vazio é o do cliente).</p>
    <div class="row"><button class="btn p" id="ok">Corrigir</button><button class="btn" data-fechar>Cancelar</button></div>`,
  m => {
    $("#cx", m).value = l.pedido.prefixo || ""; $("#co", m).value = l.pedido.molde || ""; $("#cm", m).value = l.pedido.malha || "";
    $("#ok", m).onclick = () => agir(async () => {
      await api(`/versoes/${vid}/artigos/${l.pedido_artigo_id}/corrigir`, {method: "POST", body: {prefixo: $("#cx", m).value || null, molde: $("#co", m).value || null, malha: $("#cm", m).value || null}});
      fechar(); proposta(id); }, "Artigo corrigido: gera os SKUs");
  });
}

// PE-612: o que vem a seguir, por extenso (o botão certo está nas ações, à direita)
function proximoPasso(d, ultima) {
  if (d.cancelada) return "";
  const dono = d.e_dono, faltam = d.tarefas.filter(t => t.estado === "pedida").length;
  const design = faltam ? `a Design entregar ${faltam === 1 ? "a maquete que falta" : `as ${faltam} maquetes que faltam`}.${dono ? " Avisamos-te quando chegar a última." : ""}`
    : dono ? "pedir à Design as maquetes dos artigos novos (cartão Design, em baixo)." : "o comercial pedir as maquetes dos artigos novos.";
  const texto = {
    em_preparacao: ultima && ultima.estado === "rascunho" ? (dono ? "rever as linhas e enviar ao cliente (Enviar ao cliente)." : "o comercial enviar a proposta ao cliente.") : "",
    aguarda_design: design,
    aguarda_cliente: dono ? "registar a resposta do cliente quando chegar (Registar resposta do cliente)." : "a resposta do cliente.",
    a_codificar: dono ? "gerar os SKUs (Gerar SKUs)." : "o comercial gerar os SKUs.",
    aguarda_validacao_sku: "o validador confirmar os SKUs.",
    em_producao: "a produção terminar a encomenda.",
    a_registar_sage: pode("registar_fatura") ? "registar a fatura do Sage (Registar fatura)." : "registar a fatura no Sage.",
    erro_sage: "resolver o erro no Sage (ver o aviso em baixo).",
  }[d.estado];
  return texto ? `<div class="banner" role="note"><b>Próximo passo:</b> ${texto}</div>` : "";
}

async function proposta(id, versao) {
  clearInterval(POLL);
  const d = await api(`/propostas/${id}` + (versao ? `?versao=${versao}` : ""));
  REV = d.revisao; PID = id;
  const v = d.versoes.find(x => x.id === d.versao), ultima = d.versoes.findLast(x => !x.desistida);
  const rasc = v && v.estado === "rascunho", edita = rasc && d.e_dono && !d.cancelada, idx = ORDEM.indexOf(d.estado);
  const total = d.linhas.reduce((s, l) => s + l.qtd * Number(l.preco_unit), 0), acoes = [];
  if (d.e_dono && !d.cancelada) {
    if (ultima.estado === "rascunho") acoes.push('<button class="btn p" id="a-enviar">Enviar ao cliente</button>');
    if (ultima.estado === "pendente") acoes.push('<button class="btn p" id="a-resp">Registar resposta do cliente</button>');
    if (d.estado === "a_codificar") acoes.push('<button class="btn p" id="a-skus">Gerar SKUs</button>');
    if (!["rascunho", "pendente"].includes(ultima.estado)) acoes.push('<button class="btn" id="a-nv">Nova versão</button>');
    if (d.pode_desistir) acoes.push('<button class="btn" id="a-desist">Desistir da alteração</button>');
    if (CANCELAVEL.includes(d.estado)) acoes.push('<button class="btn d" id="a-canc">Cancelar</button>');
  }
  if (d.estado === "a_registar_sage" && pode("registar_fatura")) acoes.unshift('<button class="btn p" id="a-fat">Registar fatura</button>');
  const corrigir = d.e_dono && !d.cancelada && d.estado === "a_codificar" && v && v.id === ultima.id ? artigosACorrigir(d) : [];
  $("#main").innerHTML = `<a href="#/propostas" class="small mut">← Propostas</a>
    <div class="top"><div><h1><span class="mono">${esc(d.numero)}</span> ${pill(d.estado)}</h1><p class="sub">${esc(d.cliente)}${d.e_dono ? " · a tua proposta" : ""}</p>
    <ol class="steps" aria-label="Fases da proposta">${ORDEM.map((e, i) => `<li class="${d.estado === e ? "on" : i < idx ? "done" : ""}"${d.estado === e ? ' aria-current="step"' : ""}>${i < idx ? '<span aria-hidden="true">✓ </span>' : ""}${ESTADOS[e][0]}</li>`).join("")}</ol></div><div class="row">${acoes.join("")}</div></div>
    ${proximoPasso(d, ultima)}
    ${d.sage_bloqueio ? `<div class="banner"><b>Ainda não seguiu para o Sage:</b> ${esc(d.sage_bloqueio)}</div>` : ""}
    <div class="tabs">${d.versoes.map(x => `<span class="tab ${x.id === d.versao ? "on" : ""}" data-v="${x.id}">v${x.n} · ${VERSAO[x.estado][0]}</span>`).join("")}</div>
    <div class="grid2"><div>
      <div class="card"><div class="top" style="margin:0 0 8px"><h2>Linhas · ${esc(v ? v.tipo : "")} ${v && v.aa ? `<span class="pill ok">AA ${esc(v.aa)}</span>` : ""}</h2>
        ${edita ? '<div class="row"><button class="btn s" id="grelha">Grelha cor × tamanho</button><button class="btn s" id="csv">Importar CSV</button><button class="btn s" id="add">+ Adicionar linha</button></div>' : ""}</div>
        <div id="aviso-rev"></div>
        ${d.linhas.length ? `<table><tr><th>Artigo</th><th>Cor</th><th>Tam.</th><th class="num">Qtd</th><th class="num">Preço</th><th class="num">Subtotal</th>${edita ? "<th></th>" : ""}</tr>
        ${d.linhas.map(l => linhaHtml(l, edita)).join("")}<tr><td colspan="5" class="num"><b>Total</b></td><td class="num"><b>${eur(total)}</b></td>${edita ? "<td></td>" : ""}</tr></table>` : '<div class="empty">Sem linhas.</div>'}</div>
      ${corrigir.length ? `<div class="card"><h2>Artigos por codificar</h2>${corrigir.map(l => `<button class="btn s" data-corrigir="${l.pedido_artigo_id}">Corrigir artigo: ${esc(l.artigo_novo)}</button>`).join(" ")}</div>` : ""}
      ${diffHtml(d.diff)}${designHtml(d, edita)}
    </div><div>
      <div class="card"><h2>Versões</h2>${d.versoes.map(x => `<div style="margin-bottom:8px">${pill(x.estado, VERSAO)} <b>v${x.n}</b> <span class="mut small">${eur(x.total)}</span>
        <div class="small mut">${x.enviada_em ? "enviada " + dt(x.enviada_em) : ""}${x.decidida_em ? " · decidida " + dt(x.decidida_em) : ""}${x.desistida ? " · abandonada: " + esc(x.motivo_desistencia) : ""}</div>${x.evidencia ? `<div class="small">“${esc(x.evidencia)}”</div>` : ""}</div>`).join("")}</div>
      <div id="sugestoes-da-proposta"></div>
      <div class="card"><h2>Histórico</h2><ul class="tl">${d.eventos.map(e => `<li><b>${esc(e.tipo.replaceAll("_", " "))}</b><div class="small mut">${dt(e.quando)}${e.para ? " → " + esc(e.para) : ""}</div></li>`).join("")}</ul></div>
    </div></div>`;
  separadores($("#main"), t => proposta(id, +t.dataset.v));
  if (ME.sugestoes && d.e_dono) cartaoSugestoes(id);
  const on = (s, fn) => { if ($(s)) $(s).onclick = fn; };
  on("#a-enviar", () => envioDialog(id, ultima.id));
  on("#a-nv", () => agir(async () => { await api(`/propostas/${id}/versoes`, {method: "POST"}); proposta(id); }, "Nova versão criada"));
  on("#a-skus", () => agir(async () => { await api(`/versoes/${ultima.versao_aprovada || ultima.id}/gerar-skus`, {method: "POST"}); proposta(id); }, "SKUs gerados"));
  on("#a-canc", () => modal('<h2>Cancelar proposta</h2><div class="f"><label>Motivo (obrigatório)</label><textarea id="m"></textarea></div><div class="row"><button class="btn d" id="ok">Cancelar proposta</button><button class="btn" data-fechar>Voltar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { await api(`/propostas/${id}/cancelar`, {method: "POST", body: {motivo: $("#m", m).value}}); fechar(); proposta(id); }, "Proposta cancelada"); }));
  on("#a-fat", () => modal('<h2>Registar fatura</h2><p class="sub">Depois de criares a fatura no Sage, escreve aqui o número dela. A proposta fica registada.</p><div class="f"><label>Número da fatura no Sage</label><input id="rf" maxlength="60"></div><div class="row"><button class="btn p" id="ok">Registar</button><button class="btn" data-fechar>Voltar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { await api(`/propostas/${id}/fatura`, {method: "POST", body: {ref_sage: $("#rf", m).value}}); fechar(); proposta(id); }, "Fatura registada"); }));
  on("#a-resp", () => respostaDialog(id, ultima.id));
  on("#a-desist", () => modal('<h2>Desistir da alteração</h2><p class="sub">A proposta volta à última versão aprovada. O que foi pedido depois dela fica abandonado.</p><div class="f"><label>Motivo (obrigatório)</label><textarea id="md"></textarea></div><div class="row"><button class="btn p" id="ok">Voltar à versão aprovada</button><button class="btn" data-fechar>Cancelar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { await api(`/propostas/${id}/desistir-alteracao`, {method: "POST", body: {motivo: $("#md", m).value}}); fechar(); proposta(id); }, "Alteração abandonada"); }));
  on("#add", () => linhaDialog(id, v.id));
  on("#csv", () => csvDialog(id, v.id, d.linhas));
  on("#grelha", () => grelhaDialog(id, v.id));
  $$("[data-el]").forEach(b => { b.onclick = () => linhaEditDialog(id, d.linhas.find(l => l.id === +b.dataset.el)); });
  $$("[data-rl]").forEach(b => { b.onclick = () => agir(async () => { const r = await api(`/linhas/${b.dataset.rl}?revisao=${REV}`, {method: "DELETE"}); REV = r.revisao; proposta(id, v.id); }, "Linha removida"); });
  if (edita) POLL = setInterval(async () => {   // outra pessoa gravou? (PE-107: edição simultânea)
    try { const r = await api(`/propostas/${id}/revisao?versao=${v.id}`);
      if (r.revisao !== REV && $("#aviso-rev")) { clearInterval(POLL); $("#aviso-rev").innerHTML = '<div class="card warnbox">Outra pessoa alterou esta versão. <a href="#" id="rec">Recarregar</a> (as tuas alterações por gravar perdem-se).</div>'; $("#rec").onclick = e => { e.preventDefault(); proposta(id, v.id); }; }
    } catch { /* offline: tenta no próximo ciclo */ } }, 8000);
  $$(".ep").forEach(a => { a.onclick = e => { e.preventDefault(); precoDialog(id, a.dataset.l); }; });
  $$("[data-tarefa]").forEach(b => { b.onclick = () => modal('<h2>Pedir maquete</h2><div class="f"><label>Briefing</label><textarea id="br" placeholder="Descreve a peça, emblema, cores…"></textarea></div><div class="row"><button class="btn p" id="ok">Pedir ao Design</button><button class="btn" data-fechar>Cancelar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { await api(`/propostas/${id}/design`, {method: "POST", body: {pedido_artigo_id: +b.dataset.tarefa, briefing: $("#br", m).value}}); fechar(); proposta(id); }, "Maquete pedida"); }); });
  $$("[data-alt]").forEach(b => { b.onclick = () => modal('<h2>Pedir alteração à maquete</h2><div class="f"><label>O que mudar</label><textarea id="mo"></textarea></div><div class="row"><button class="btn p" id="ok">Pedir</button><button class="btn" data-fechar>Cancelar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { await api(`/design/tarefas/${b.dataset.alt}/alteracao`, {method: "POST", body: {motivo: $("#mo", m).value}}); fechar(); proposta(id); }, "Alteração pedida"); }); });
  $$("[data-cancela]").forEach(b => { b.onclick = () => modal('<h2>Cancelar o pedido de maquete</h2><p class="sub">As versões já enviadas mantêm a maquete que o cliente viu.</p><div class="f"><label>Motivo (obrigatório)</label><textarea id="mc"></textarea></div><div class="row"><button class="btn d" id="ok">Cancelar pedido</button><button class="btn" data-fechar>Voltar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { await api(`/design/tarefas/${b.dataset.cancela}/cancelar`, {method: "POST", body: {motivo: $("#mc", m).value}}); fechar(); proposta(id); }, "Pedido cancelado"); }); });
  $$("[data-troca]").forEach(b => { b.onclick = () => modal('<h2>Trocar o artigo</h2><p class="sub">As linhas deste rascunho passam para o outro artigo novo e o Design recebe um pedido com o mesmo briefing.</p><div class="f"><label>ID do outro pedido de artigo novo</label><input id="pn" inputmode="numeric"></div><p class="small mut">Faz primeiro a pesquisa e o pedido em <a href="#/artigos" data-fechar>Artigos</a>.</p><div class="row"><button class="btn p" id="ok">Trocar</button><button class="btn" data-fechar>Voltar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { const r = await api(`/design/tarefas/${b.dataset.troca}/trocar-artigo`, {method: "POST", body: {pedido_artigo_id: +$("#pn", m).value, revisao: REV}}); REV = r.revisao; fechar(); proposta(id); }, "Artigo trocado"); }); });
  $$("[data-corrigir]").forEach(b => { b.onclick = () => corrigirDialog(id, v.id, corrigir.find(l => l.pedido_artigo_id === +b.dataset.corrigir)); });
  $$(".dl").forEach(a => { a.onclick = e => { e.preventDefault(); descarregar(a.dataset.h, a.dataset.n); }; });
}
async function envioDialog(pid, vid) {
  const cs = await api(`/propostas/${pid}/contactos`);
  if (!cs.length) return toast("O cliente não tem contactos: adiciona um antes de enviar", true);
  modal(`<h2>Enviar ao cliente</h2><p class="sub">Vês primeiro o email e o PDF; só sai quando confirmares.</p>
    <div class="f"><label>Destinatário</label><select id="para">${cs.map(c => `<option value="${esc(c.email)}">${esc(c.nome)} · ${esc(c.email)}${c.pode_aprovar ? " (pode aprovar)" : ""}</option>`).join("")}</select></div>
    <div class="row"><button class="btn p" id="prep">Pré-visualizar</button><button class="btn" data-fechar>Cancelar</button></div><div id="pv"></div>`, m => {
    $("#prep", m).onclick = () => agir(async () => {
      const p = await api(`/versoes/${vid}/envio`, {method: "POST", body: {para: $("#para", m).value}});
      $("#pv", m).innerHTML = `<div class="card" style="margin-top:14px"><div class="small mut">Para</div><div>${esc(p.para)}</div><div class="small mut" style="margin-top:8px">Assunto</div><div><b>${esc(p.assunto)}</b></div>
        <div class="small mut" style="margin-top:8px">Mensagem</div><div style="white-space:pre-wrap">${esc(p.corpo)}</div>
        <div class="small mut" style="margin-top:8px">Anexo</div><a href="#" id="ver">Ver o PDF (${p.maquetes} maquete(s) incluída(s))</a> <span class="mono small mut">${esc(p.pdf_hash.slice(0, 12))}…</span></div>
        <div class="row" style="margin-top:12px"><button class="btn p" id="conf">Confirmar e enviar</button></div>`;
      $("#ver", m).onclick = async e => { e.preventDefault(); const r = await fetch(`/api/envios/${p.envio_id}/pdf`, {headers: {"X-Utilizador": ME.id}}); window.open(URL.createObjectURL(await r.blob()), "_blank"); };
      $("#conf", m).onclick = () => agir(async () => { await api(`/envios/${p.envio_id}/confirmar`, {method: "POST"}); fechar(); proposta(pid); }, "Email enviado (canal de desenvolvimento: não sai para fora)"); }); });
}
async function descarregar(hash, nome) {
  const r = await fetch("/api/ficheiros/" + hash, {headers: {"X-Utilizador": ME.id}});
  if (!r.ok) return toast("Ficheiro indisponível", true);
  Object.assign(document.createElement("a"), {href: URL.createObjectURL(await r.blob()), download: nome}).click();
}
function respostaDialog(id, vid) {
  modal(`<h2>Resposta do cliente</h2><p class="sub">Nunca há aprovação parcial: “aprovo mas…” e “só com X” criam uma nova versão.</p>
    <div class="f"><label>O que respondeu</label><select id="t"><option value="aprovacao">Aprovou a versão</option><option value="alteracao">Pediu alterações (inclui aprovação com ressalvas ou parcial)</option><option value="duvida">Tem uma dúvida</option></select></div>
    <div class="f"><label>Evidência (trecho do email ou nota)</label><textarea id="ev"></textarea></div>
    <div class="row"><div class="f"><label>Email do remetente</label><input id="em" placeholder="rui@clube.pt"></div><div class="f"><label>Responde ao email (Message-ID)</label><input id="irt" placeholder="vazio = esta versão"></div></div>
    <div class="f"><label>Justificação (se o remetente não tem “pode aprovar”)</label><input id="ju"></div>
    <div class="row"><button class="btn p" id="ok">Registar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    $("#ok", m).onclick = () => agir(async () => {
      const irt = $("#irt", m).value.trim();
      await api(`/propostas/${id}/resposta`, {method: "POST", body: {tipo: $("#t", m).value, evidencia: $("#ev", m).value,
        remetente_email: $("#em", m).value || null, justificacao: $("#ju", m).value || null, ...(irt ? {in_reply_to: irt} : {versao_id: vid})}});
      fechar(); proposta(id); }, "Resposta registada"); });
}
function precoDialog(pid, lid) {
  modal(`<h2>Preço da linha</h2><p class="sub">Fora do teto da tabela é preciso a aprovação de outra pessoa.</p><div class="f"><label>Preço unitário (€)</label><input id="p" inputmode="decimal"></div>
    <div class="row"><button class="btn p" id="ok">Guardar</button><button class="btn" id="tb">Usar preço de tabela</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    $("#ok", m).onclick = () => agir(async () => { await api(`/linhas/${lid}/preco`, {method: "POST", body: {preco: $("#p", m).value.replace(",", ".")}}); fechar(); proposta(pid); }, "Preço guardado");
    $("#tb", m).onclick = () => agir(async () => {
      const r = await api(`/linhas/${lid}/preco`, {method: "POST", body: {}});
      if (r.preco === null) throw new Error("Não há preço de tabela para esta linha");
      fechar(); proposta(pid); }, "Preço de tabela aplicado"); });
}
function persTexto(ps) { return ps.map(p => p.codigo + ":" + p.valor).join(", "); }
function persLer(txt) { return txt.split(",").map(s => s.trim()).filter(Boolean).map(s => { const [codigo, ...r] = s.split(":"); return {codigo: codigo.trim().toUpperCase(), valor: r.join(":").trim()}; }); }
function linhaEditDialog(pid, l) {
  modal(`<h2>Editar linha</h2><p class="sub mono">${esc(l.sku || l.artigo_novo)}</p>
    <div class="row"><div class="f"><label>Cor (CCCC)</label><input id="cor" class="mono" maxlength="4" value="${esc(l.cor)}"></div>
    <div class="f"><label>Tamanho</label><select id="tam">${optCat("tamanho")}</select></div><div class="f"><label>Quantidade</label><input id="qtd" type="number" min="1" value="${l.qtd}"></div></div>
    <div class="f"><label>Personalizações (NOME:Rui, NUMC:7)</label><input id="pers" value="${esc(persTexto(l.personalizacoes))}"></div>
    <div class="row"><button class="btn p" id="ok">Guardar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    $("#tam", m).value = l.tamanho;
    $("#ok", m).onclick = () => agir(async () => {
      const r = await api(`/linhas/${l.id}`, {method: "PATCH", body: {cor: $("#cor", m).value, tamanho: $("#tam", m).value, qtd: +$("#qtd", m).value, personalizacoes: persLer($("#pers", m).value), revisao: REV}});
      REV = r.revisao; fechar(); proposta(pid); }, "Linha atualizada"); });
}
function grelhaDialog(pid, vid) {
  const tams = CAT.tamanho;
  const linhaCor = () => `<tr><td><input class="mono cg" maxlength="4" placeholder="AZBR" style="width:80px"></td>${tams.map(t => `<td><input class="qg" data-t="${esc(t.codigo)}" type="number" min="0" style="width:62px"></td>`).join("")}</tr>`;
  modal(`<h2>Grelha cor × tamanho</h2><p class="sub">Um artigo, várias cores e tamanhos de uma vez. Tamanhos vazios ou a 0 ficam de fora.</p>
    <div class="tabs"><span class="tab on" data-m="e">Artigo existente</span><span class="tab" data-m="n">Artigo novo</span></div>
    <div id="mx" class="f"><label>Código do artigo (15 caracteres)</label><input id="sku" class="mono" maxlength="15" placeholder="26LC012COAZBRXL"></div>
    <div id="mn" class="f" hidden><label>ID do pedido de artigo novo</label><input id="pa" inputmode="numeric"></div>
    <table id="gr"><tr><th>Cor</th>${tams.map(t => `<th class="num">${esc(t.codigo)}</th>`).join("")}</tr>${linhaCor()}</table>
    <div class="row" style="margin:8px 0"><button class="btn s" id="mais">+ cor</button><div class="f" style="margin:0"><input id="pr" inputmode="decimal" placeholder="Preço unit. (vazio = tabela)"></div></div>
    <div class="row"><button class="btn p" id="ok">Adicionar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    let modo = "e";
    separadores(m, t => { modo = t.dataset.m; $("#mx", m).hidden = modo !== "e"; $("#mn", m).hidden = modo !== "n"; });
    $("#mais", m).onclick = () => $("#gr", m).insertAdjacentHTML("beforeend", linhaCor());
    $("#ok", m).onclick = () => agir(async () => {
      const cores = [...$$("#gr tr", m)].slice(1).map(tr => ({cor: $(".cg", tr).value.trim(), q: Object.fromEntries([...$$(".qg", tr)].map(i => [i.dataset.t, +i.value || 0]))}))
        .filter(c => Object.values(c.q).some(x => x > 0));
      if (!cores.length) throw new Error("Indica pelo menos uma quantidade");
      if (cores.some(c => c.cor.length !== 4)) throw new Error("A cor tem 4 caracteres (CCCC)");
      const preco = $("#pr", m).value.trim().replace(",", ".");
      for (const c of cores) {
        const body = {cor: c.cor, quantidades: c.q, revisao: REV, ...(preco ? {preco_unit: preco} : {})};
        if (modo === "e") body.sku_codigo = $("#sku", m).value.trim().toUpperCase(); else body.pedido_artigo_id = +$("#pa", m).value;
        REV = (await api(`/versoes/${vid}/grelha`, {method: "POST", body})).revisao;
      }
      fechar(); proposta(pid, vid); }, "Grelha adicionada"); });
}
function linhaDialog(pid, vid) {
  modal(`<h2>Adicionar linha</h2><div class="tabs"><span class="tab on" data-m="e">Artigo existente</span><span class="tab" data-m="n">Artigo novo</span></div>
    <div id="mx"><div class="f"><label>Código do artigo (15 caracteres, do Sage)</label><input id="sku" class="mono" maxlength="15" placeholder="26LC012COAZBRXL"></div>
    <p class="small mut">Não sabes o código? Pesquisa em <a href="#/artigos" data-fechar>Artigos</a>.</p></div>
    <div id="mn" hidden><div class="f"><label>ID do pedido de artigo novo</label><input id="pa" inputmode="numeric"></div><p class="small mut">Faz primeiro a pesquisa e o pedido em <a href="#/artigos" data-fechar>Artigos</a>.</p></div>
    <div class="row"><div class="f"><label>Cor (CCCC)</label><input id="cor" class="mono" maxlength="4" placeholder="AZBR"></div><div class="f"><label>Tamanho</label><select id="tam">${optCat("tamanho")}</select></div>
    <div class="f"><label>Quantidade</label><input id="qtd" type="number" min="1" value="10"></div></div>
    <div class="f"><label>Personalizações (NOME:Rui, NUMC:7 — separadas por vírgula)</label><input id="pers"></div>
    <div class="row"><button class="btn p" id="ok">Adicionar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    let modo = "e";
    separadores(m, t => { modo = t.dataset.m; $("#mx", m).hidden = modo !== "e"; $("#mn", m).hidden = modo !== "n"; });
    $("#ok", m).onclick = () => agir(async () => {
      const pers = $("#pers", m).value.split(",").map(s => s.trim()).filter(Boolean).map(s => { const [codigo, ...r] = s.split(":"); return {codigo: codigo.trim().toUpperCase(), valor: r.join(":").trim()}; });
      const body = {cor: $("#cor", m).value, tamanho: $("#tam", m).value, qtd: +$("#qtd", m).value, personalizacoes: pers, revisao: REV};
      if (modo === "e") body.sku_codigo = $("#sku", m).value.trim().toUpperCase(); else body.pedido_artigo_id = +$("#pa", m).value;
      const r = await api(`/versoes/${vid}/linhas`, {method: "POST", body}); REV = r.revisao; fechar(); proposta(pid, vid);
      if (r.preco_sugerido) toast("Preço de tabela aplicado: " + eur(r.preco_sugerido)); }, "Linha adicionada"); });
}

// ------------------------------------------------------------ artigos
async function artigos() {
  const cs = await api("/clientes");
  $("#main").innerHTML = `<h1>Artigos</h1><p class="sub">Pesquisa obrigatória no catálogo antes de pedir uma maquete: por omissão reutiliza-se o artigo existente.</p>
    <div class="card"><div class="row"><div class="f"><label>Cliente (prefixos)</label><select id="c"><option value="">—</option>${cs.map(c => `<option value="${c.id}">${esc(c.nome)}</option>`).join("")}</select></div>
    <div class="f"><label>Molde</label><select id="mo">${optCat("molde", 1)}</select></div><div class="f"><label>Malha</label><select id="ml">${optCat("malha", 1)}</select></div>
    <div class="f"><label>Cor</label><select id="co">${optCat("cor", 1)}</select></div><div class="f"><label>Texto</label><input id="tx" placeholder="parte do código"></div></div>
    <button class="btn p" id="go">Pesquisar</button></div><div id="res"></div>`;
  $("#go").onclick = () => agir(async () => {
    const q = new URLSearchParams(Object.entries({cliente_id: $("#c").value, molde: $("#mo").value, malha: $("#ml").value, cor: $("#co").value, texto: $("#tx").value}).filter(([, v]) => v));
    const r = await api("/artigos/pesquisa?" + q);
    $("#res").innerHTML = `<div class="card"><h2>${r.total} candidato(s) <span class="mut small">· pesquisa nº ${r.pesquisa_id} registada</span></h2>
      ${r.resultados.length ? `<table><tr><th>Código</th><th>Categoria</th><th>Origem</th></tr>${r.resultados.map(x => `<tr><td class="mono">${esc(x.codigo)}</td><td>${esc(x.categoria)}</td><td>${x.origem === "sage" ? "Sage" : "Só na app"}</td></tr>`).join("")}</table>` : '<div class="empty">Nada encontrado: podes pedir um artigo novo.</div>'}
      <div style="margin-top:12px"><button class="btn" id="novo">Pedir artigo novo</button></div></div>`;
    $("#novo").onclick = () => pedidoDialog(r);
  });
}
function pedidoDialog(r) {
  modal(`<h2>Pedir artigo novo</h2>${r.total ? `<div class="banner">A pesquisa encontrou ${r.total} candidato(s). Explica porque não os reutilizas.</div>` : ""}
    <div class="f"><label>Descrição</label><input id="d"></div><div class="row"><div class="f"><label>Malha</label><select id="ml2">${optCat("malha", 1)}</select></div><div class="f"><label>Molde (vazio = número novo)</label><select id="mo2">${optCat("molde", 1)}</select></div></div>
    <div class="f"><label>Cores (códigos separados por vírgula)</label><input id="cs" placeholder="AZ,BR"></div>
    ${r.total ? '<div class="f"><label>Motivo de não reutilizar</label><input id="mt"></div>' : ""}
    <div class="row"><button class="btn p" id="ok">Criar pedido</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    $("#ok", m).onclick = () => agir(async () => {
      const p = await api("/pedidos-artigo", {method: "POST", body: {pesquisa_id: r.pesquisa_id, descricao: $("#d", m).value, malha: $("#ml2", m).value || null,
        molde: $("#mo2", m).value || null, cores: $("#cs", m).value.split(",").map(s => s.trim().toUpperCase()).filter(Boolean),
        motivo_nao_reutilizar: $("#mt", m) ? $("#mt", m).value : null}});
      modal(`<h2>Pedido criado</h2><p>ID do pedido: <b class="mono">${p.id}</b>. Usa-o ao adicionar uma linha de “artigo novo” numa proposta.</p><button class="btn p" data-fechar>OK</button>`); }); });
}

// ------------------------------------------------------------ design
// PE-612: o prazo diz "Atrasado" em texto (não só pela cor); a última maquete aparece em miniatura
const prazoHtml = t => t.prazo ? `<span class="nowrap">${new Date(t.prazo).toLocaleDateString("pt-PT")}</span>${t.atrasada ? ' <span class="pill bad">Atrasado</span>' : ""}` : '<span class="mut">—</span>';
function miniaturaHtml(t) {
  const m = t.maquetes[t.maquetes.length - 1];
  if (!m) return "";
  if (/\.pdf$/i.test(m.nome)) return `<a href="#" class="dl small" data-h="${m.hash}" data-n="${esc(m.nome)}">PDF: ${esc(m.nome)}</a>`;
  return `<a href="#" class="dl mini" data-h="${m.hash}" data-n="${esc(m.nome)}" title="Descarregar ${esc(m.nome)}"><img alt="Maquete ${m.n} de ${esc(t.artigo)}" data-mini="${m.hash}"></a>`;
}
async function miniaturas() {      // pelo endpoint de download, com a mesma autenticação; data: passa na CSP
  for (const img of $$("img[data-mini]")) {
    try {
      const r = await fetch("/api/ficheiros/" + img.dataset.mini, {headers: {"X-Utilizador": ME.id}});
      if (!r.ok || !(r.headers.get("content-type") || "").startsWith("image/")) continue;
      const blob = await r.blob();
      img.src = await new Promise((ok, falha) => { const f = new FileReader(); f.onload = () => ok(f.result); f.onerror = falha; f.readAsDataURL(blob); });
    } catch { /* sem miniatura: fica o texto alternativo */ }
  }
}
async function design() {
  const ts = await api("/design/tarefas"), eDesign = pode("gerir_tarefa_design");
  $("#main").innerHTML = `<h1>Design</h1><p class="sub">Tarefas de maquete. ${eDesign ? "Entrega a maquete; o comercial pode pedir alterações." : "As maquetes dos teus artigos novos."}</p>
    <div class="card">${ts.length ? `<table><tr><th>Proposta</th><th>Artigo</th><th>Briefing</th><th>Prazo</th><th>Maquete</th><th>Estado</th><th></th></tr>${ts.map(t => `<tr><td><a href="#/propostas/${t.proposta_id}" class="mono">${esc(t.numero)}</a></td><td>${esc(t.artigo)}</td>
      <td class="small briefing">${esc(t.briefing)}</td><td>${prazoHtml(t)}</td><td>${miniaturaHtml(t)}</td><td>${pill(t.estado, TAREFA)}</td>
      <td>${eDesign && t.estado === "pedida" ? `<button class="btn s" data-e="${t.id}">Entregar maquete</button>` : ""}</td></tr>`).join("")}</table>` : '<div class="empty">Sem tarefas.</div>'}</div>`;
  $$(".dl").forEach(a => { a.onclick = e => { e.preventDefault(); descarregar(a.dataset.h, a.dataset.n); }; });
  miniaturas();
  $$("[data-e]").forEach(b => { b.onclick = () => modal('<h2>Entregar maquete</h2><div class="f"><label>Ficheiro (PNG, JPEG ou PDF)</label><input type="file" id="fi" accept="image/png,image/jpeg,application/pdf"></div><div class="row"><button class="btn p" id="ok">Entregar</button><button class="btn" data-fechar>Cancelar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => {
      const f = $("#fi", m).files[0]; if (!f) throw new Error("Escolhe um ficheiro");
      const bytes = new Uint8Array(await f.arrayBuffer()); let bin = ""; bytes.forEach(x => { bin += String.fromCharCode(x); });
      await api(`/design/tarefas/${b.dataset.e}/maquete`, {method: "POST", body: {nome: f.name, tipo: f.type, conteudo_base64: btoa(bin)}}); fechar(); design(); }, "Maquete entregue"); }); });
}

// ------------------------------------------------------------ SKUs
async function skus() {
  const [ps, g] = await Promise.all([api("/skus/pendentes"), api("/guardrail")]);
  $("#main").innerHTML = `<h1>SKUs a validar</h1><p class="sub">Guardrail humana: ${g.ativa ? "ativa" : "desligada"}. Quem aprovou a versão não valida os seus SKUs.</p>
    <div class="card"><b>Critério para desligar a guardrail</b><div class="small mut">${g.unidades} nó(s) de catálogo validados sem correção ${g.ultima_correcao ? "desde " + dt(g.ultima_correcao) : ""} · ${g.cumpre ? "critério cumprido" : "ainda não cumprido (200 nós e 28 dias)"}</div></div>
    <div class="card">${ps.length ? `<div class="row" style="margin-bottom:10px"><button class="btn p" data-a="aprovado">Aprovar selecionados</button><button class="btn" data-a="corrigido">Corrigir…</button><button class="btn d" data-a="rejeitado">Rejeitar…</button></div>
    <table><tr><th></th><th>SKU</th><th>Proposta</th><th>Gerado</th></tr>${ps.map(s => `<tr><td><input type="checkbox" class="ck" value="${s.id}" style="width:auto" ${s.aprovador === ME.id ? 'disabled title="aprovaste esta versão"' : ""}></td><td class="mono">${esc(s.codigo)}</td><td>${esc(s.numero)}</td><td class="mut">${dt(s.gerado_em)}</td></tr>`).join("")}</table>` : '<div class="empty">Nada por validar.</div>'}</div>`;
  $$("[data-a]").forEach(b => { b.onclick = () => {
    const ids = $$(".ck:checked").map(c => +c.value); if (!ids.length) return toast("Seleciona pelo menos um SKU", true);
    const a = b.dataset.a, exec = (motivo, tipo) => agir(async () => { await api("/skus/validar", {method: "POST", body: {ids, acao: a, motivo, tipo_erro: tipo}}); fechar(); skus(); }, "Validação registada");
    if (a === "aprovado") return exec(null, null);
    modal(`<h2>${a === "corrigido" ? "Corrigir" : "Rejeitar"} ${ids.length} SKU(s)</h2><div class="f"><label>Tipo de erro</label><select id="te"><option>malha</option><option>cor</option><option>molde</option><option>prefixo</option><option>tamanho</option><option>outro</option></select></div>
      <div class="f"><label>Motivo</label><textarea id="mo"></textarea></div><div class="row"><button class="btn p" id="ok">Confirmar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => { $("#ok", m).onclick = () => exec($("#mo", m).value, $("#te", m).value); });
  }; });
}

// ------------------------------------------------------------ preços
async function precos() {
  const hist = await api("/precos");
  $("#main").innerHTML = `<h1>Tabela de preços</h1><p class="sub">Importa um CSV (colunas: tipo; chave; escalao_qtd; valor; inicio; fim). Vê a pré-visualização antes de confirmar: é tudo ou nada.</p>
    <div class="card"><div class="f"><label>Nome</label><input id="n" value="Tabela ${new Date().getFullYear()}"></div><div class="f"><label>CSV</label><textarea id="csv" rows="6" class="mono" placeholder="tipo;chave;escalao_qtd;valor;inicio;fim&#10;pai;26AB012;1;9,50;2026-01-01;2026-12-31"></textarea></div>
    <div class="row"><input type="file" id="fi" accept=".csv,text/csv" style="max-width:260px"><button class="btn" id="pv">Pré-visualizar</button><button class="btn p" id="imp" disabled>Importar</button></div><div id="out" style="margin-top:12px"></div></div>
    <div class="card"><h2>Importações</h2>${hist.length ? `<table>${hist.map(h => `<tr><td>${esc(h.nome)}</td><td class="mut">${dt(h.importada_em)} · ${esc(h.por)}</td></tr>`).join("")}</table>` : '<div class="empty">Ainda nada importado.</div>'}</div>`;
  $("#fi").onchange = async e => { $("#csv").value = await e.target.files[0].text(); };
  $("#pv").onclick = () => agir(async () => {
    const r = await api("/precos/pre-visualizar", {method: "POST", body: {texto: $("#csv").value}}); $("#imp").disabled = !r.ok;
    $("#out").innerHTML = r.erros.length ? `<div class="banner" style="background:color-mix(in srgb,var(--bad) 14%,transparent);color:var(--bad)">${r.erros.map(e => `linha ${e.linha}: ${esc(e.motivo)}`).join("<br>")}</div>`
      : `<div class="banner">${r.total} linhas válidas.</div><table><tr><th>Tipo</th><th>Chave</th><th class="num">Escalão</th><th class="num">Valor</th><th>Vigência</th></tr>${r.linhas.slice(0, 20).map(l => `<tr><td>${esc(l.tipo)}</td><td class="mono">${esc(l.chave)}</td><td class="num">${l.escalao}</td><td class="num">${eur(l.valor)}</td><td>${l.inicio} → ${l.fim || "…"}</td></tr>`).join("")}</table>`; });
  $("#imp").onclick = () => agir(async () => { await api("/precos/importar", {method: "POST", body: {texto: $("#csv").value, nome: $("#n").value}}); precos(); }, "Tabela importada");
}

// ------------------------------------------------------------ pipeline (PE-108)
const PIPE = {estado: "", comercial: "", cliente: "", pagina: 1};
const PIPE_ESTADOS = ["em_preparacao", "aguarda_design", "aguarda_cliente", "a_codificar", "aguarda_validacao_sku", "a_registar_sage", "erro_sage"];
const NIVEL = {ok: ["", ""], atencao: ["Atenção", "warn"], critico: ["Parada", "bad"]};
async function pipeline() {
  const q = new URLSearchParams({pagina: PIPE.pagina, tam: 25}); if (PIPE.estado) q.set("estado", PIPE.estado); if (/^\d+$/.test(PIPE.comercial)) q.set("comercial_id", PIPE.comercial); if (/^\d+$/.test(PIPE.cliente)) q.set("cliente_id", PIPE.cliente);
  const [p, lim, clientes] = await Promise.all([api("/pipeline?" + q), api("/pipeline/limiares"), api("/clientes")]);
  const ativos = PIPE_ESTADOS, paginas = Math.max(1, Math.ceil(p.total / p.tam));
  $("#main").innerHTML = `<div class="top"><div><h1>Pipeline</h1><p class="sub">${p.total} proposta(s) ativa(s), as mais paradas primeiro. As horas contam só dias úteis (09h–18h, Lisboa).</p></div>
    ${pode("gerir_pipeline") ? '<button class="btn" id="lim">Limiares</button>' : ""}</div>
    <div class="row" style="margin-bottom:12px"><select id="fe" style="max-width:220px"><option value="">Todos os estados</option>${ativos.map(e => `<option value="${e}" ${PIPE.estado === e ? "selected" : ""}>${ESTADOS[e][0]}</option>`).join("")}</select>
    <select id="fcl" style="max-width:220px"><option value="">Todos os clientes</option>${clientes.map(c => `<option value="${c.id}" ${String(PIPE.cliente) === String(c.id) ? "selected" : ""}>${esc(c.nome)}</option>`).join("")}</select>
    ${pode("ver_auditoria") || papel("design") || papel("planeamento") || papel("validador_sku") ? `<input id="fc" inputmode="numeric" placeholder="ID do comercial (só números)" style="max-width:200px" value="${esc(PIPE.comercial)}">` : ""}</div>
    <div class="card">${p.itens.length ? `<table><tr><th>Proposta</th><th>Cliente</th><th>Estado</th><th>À espera de</th><th class="num">Horas úteis</th><th></th></tr>
    ${p.itens.map(i => `<tr class="lk" data-id="${i.id}"><td class="mono">${esc(i.numero)}</td><td>${esc(i.cliente)}</td><td>${pill(i.estado)}</td><td>${esc(i.espera_de)}</td>
      <td class="num">${i.horas_uteis.toLocaleString("pt-PT")}</td><td>${NIVEL[i.nivel][0] ? `<span class="pill ${NIVEL[i.nivel][1]}">${NIVEL[i.nivel][0]}</span>` : ""}</td></tr>`).join("")}</table>
    <div class="row" style="margin-top:10px;justify-content:space-between"><span class="small mut">Página ${p.pagina} de ${paginas}</span><span class="row"><button class="btn s" id="ant" ${p.pagina <= 1 ? "disabled" : ""}>←</button><button class="btn s" id="seg" ${p.pagina >= paginas ? "disabled" : ""}>→</button></span></div>`
      : '<div class="empty">Nenhuma proposta ativa com estes filtros.</div>'}</div>`;
  $$("tr.lk").forEach(t => { t.style.cursor = "pointer"; t.onclick = () => { location.hash = "#/propostas/" + t.dataset.id; }; });
  $("#fe").onchange = e => { PIPE.estado = e.target.value; PIPE.pagina = 1; pipeline(); };
  $("#fcl").onchange = e => { PIPE.cliente = e.target.value; PIPE.pagina = 1; pipeline(); };
  if ($("#fc")) $("#fc").onchange = e => { const v = e.target.value.trim(); PIPE.comercial = /^\d*$/.test(v) ? v : ""; PIPE.pagina = 1; pipeline(); };
  if ($("#ant")) $("#ant").onclick = () => { PIPE.pagina--; pipeline(); };
  if ($("#seg")) $("#seg").onclick = () => { PIPE.pagina++; pipeline(); };
  if ($("#lim")) $("#lim").onclick = () => modal(`<h2>Limiares de espera (horas úteis)</h2><p class="sub">A proposta fica "Atenção" e depois "Parada" ao passar estes limites no estado.</p>
    <table>${lim.map(l => `<tr><td>${esc((ESTADOS[l.estado] || [l.estado])[0])}</td><td><input class="la" data-e="${l.estado}" type="number" step="0.5" value="${l.atencao_h}" style="width:80px"></td><td><input class="lc" data-e="${l.estado}" type="number" step="0.5" value="${l.critico_h}" style="width:80px"></td></tr>`).join("")}</table>
    <div class="row" style="margin-top:12px"><button class="btn p" id="ok">Guardar</button><button class="btn" data-fechar>Fechar</button></div>`, m => {
    $("#ok", m).onclick = () => agir(async () => {
      for (const a of $$(".la", m)) { const c = $(`.lc[data-e="${a.dataset.e}"]`, m);
        if (+a.value !== lim.find(l => l.estado === a.dataset.e).atencao_h || +c.value !== lim.find(l => l.estado === a.dataset.e).critico_h)
          await api(`/pipeline/limiares/${a.dataset.e}`, {method: "PUT", body: {atencao_h: +a.value, critico_h: +c.value}}); }
      fechar(); pipeline(); }, "Limiares guardados"); });
}

// ------------------------------------------------------------ catálogos (PE-123)
const CATS = [["molde", "Moldes"], ["malha", "Malhas"], ["cor", "Cores"], ["tamanho", "Tamanhos"], ["prefixo", "Prefixos XX"]];
let CATSEL = "cor";
async function catalogosAdmin() {
  const vs = await api("/manutencao/catalogos/" + CATSEL);
  const proc = ["corte", "sublimado", "merchandise", "emblema", "transfer", "outro"];
  $("#main").innerHTML = `<div class="top"><div><h1>Catálogos</h1><p class="sub">O código não se muda nem se apaga (os SKUs já gerados dependem dele): só se edita o nome e se desativa. Um valor novo só afeta SKUs futuros.</p></div><button class="btn p" id="novo">+ Novo valor</button></div>
    <div class="tabs">${CATS.map(([k, n]) => `<span class="tab ${k === CATSEL ? "on" : ""}" data-c="${k}">${n}</span>`).join("")}</div>
    <div class="card"><table><tr><th>Código</th><th>Nome</th>${CATSEL === "tamanho" ? '<th class="num">Ordem</th>' : ""}${CATSEL === "malha" ? "<th>Processo</th>" : ""}<th></th></tr>
    ${vs.map(v => `<tr style="${v.ativo ? "" : "opacity:.5"}"><td class="mono">${esc(v.codigo)}</td><td>${esc(v.nome)}</td>${CATSEL === "tamanho" ? `<td class="num">${v.ordem}</td>` : ""}${CATSEL === "malha" ? `<td>${esc(v.processo_padrao)}</td>` : ""}
      <td class="num nowrap"><button class="btn s" data-ed="${esc(v.codigo)}">Editar</button> ${CATSEL === "molde" ? `<button class="btn s" data-tm="${esc(v.codigo)}">Tamanhos</button> ` : ""}<button class="btn s ${v.ativo ? "d" : ""}" data-at="${esc(v.codigo)}" data-v="${v.ativo ? 0 : 1}">${v.ativo ? "Desativar" : "Reativar"}</button></td></tr>`).join("")}</table></div>`;
  separadores($("#main"), t => { CATSEL = t.dataset.c; catalogosAdmin(); });
  $$("[data-tm]").forEach(b => { b.onclick = () => agir(() => tamanhosDialog(b.dataset.tm)); });
  $$("[data-at]").forEach(b => { b.onclick = () => agir(async () => { await api(`/manutencao/catalogos/${CATSEL}/${b.dataset.at}/ativo`, {method: "POST", body: {ativo: b.dataset.v === "1"}}); catalogosAdmin(); }, "Atualizado"); });
  const form = (v) => `<div class="row"><div class="f"><label>Código</label><input id="cd" class="mono" ${v ? "disabled" : ""} value="${v ? esc(v.codigo) : ""}" maxlength="${CATSEL === "molde" ? 3 : 2}"></div>
      <div class="f"><label>Nome</label><input id="nm" value="${v ? esc(v.nome) : ""}"></div></div>
    ${CATSEL === "tamanho" ? `<div class="f"><label>Ordem</label><input id="or" type="number" value="${v ? v.ordem : ""}"></div>` : ""}
    ${CATSEL === "malha" ? `<div class="f"><label>Processo padrão</label><select id="pp">${proc.map(p => `<option ${v && v.processo_padrao === p ? "selected" : ""}>${p}</option>`).join("")}</select></div>` : ""}`;
  const corpo = m => ({nome: $("#nm", m).value, ...($("#or", m) ? {ordem: +$("#or", m).value} : {}), ...($("#pp", m) ? {processo_padrao: $("#pp", m).value} : {})});
  $("#novo").onclick = () => modal(`<h2>Novo valor · ${CATS.find(c => c[0] === CATSEL)[1]}</h2>${form(null)}<div class="row"><button class="btn p" id="ok">Criar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    $("#ok", m).onclick = () => agir(async () => { await api("/manutencao/catalogos/" + CATSEL, {method: "POST", body: {codigo: $("#cd", m).value, ...corpo(m)}}); fechar(); catalogosAdmin(); }, "Valor criado"); });
  $$("[data-ed]").forEach(b => { b.onclick = () => { const v = vs.find(x => x.codigo === b.dataset.ed);
    modal(`<h2>Editar ${esc(v.codigo)}</h2>${form(v)}<div class="row"><button class="btn p" id="ok">Guardar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
      $("#ok", m).onclick = () => agir(async () => { await api(`/manutencao/catalogos/${CATSEL}/${v.codigo}`, {method: "PATCH", body: corpo(m)}); fechar(); catalogosAdmin(); }, "Guardado"); }); }; });
}

// ------------------------------------------------------------ prefixos dos clientes (PE-114)
let CLIQ = "";
async function clientesPrefixos() {
  const cs = await api("/clientes/prefixos?q=" + encodeURIComponent(CLIQ));
  $("#main").innerHTML = `<h1>Clientes</h1><p class="sub">O prefixo XX entra no código de cada artigo novo. Com um só prefixo, os SKUs usam-no sozinhos; com vários, o comercial escolhe em cada artigo. Mudar aqui não altera SKUs já gerados.</p>
    <div class="card"><input id="cq" placeholder="Pesquisar nome ou código Sage…" value="${esc(CLIQ)}" style="max-width:280px;margin-bottom:10px">
    ${cs.length ? `<table><tr><th>Cliente</th><th>Código Sage</th><th>Prefixos</th><th></th></tr>
    ${cs.map(c => `<tr><td>${esc(c.nome)}</td><td class="mono">${esc(c.codigo_sage || "—")}</td><td>${c.prefixos.map(p => `<span class="pill mut">${esc(p)}</span>`).join(" ") || '<span class="pill warn">sem prefixo</span>'}</td>
      <td class="num"><button class="btn s" data-px="${c.id}">Editar</button></td></tr>`).join("")}</table>${cs.length >= 100 ? '<p class="small mut">Mostram-se 100 clientes: pesquisa para ver os outros.</p>' : ""}` : '<div class="empty">Nenhum cliente.</div>'}</div>`;
  $("#cq").onchange = e => { CLIQ = e.target.value; clientesPrefixos(); };
  $$("[data-px]").forEach(b => { b.onclick = () => agir(async () => {
    CAT = await api("/catalogos");                       // pode ter sido criado um prefixo entretanto
    const c = cs.find(x => x.id === +b.dataset.px); let sel = [...c.prefixos];
    modal(`<h2>Prefixos de ${esc(c.nome)}</h2><div id="pxs" style="margin-bottom:10px"></div>
      <div class="f"><label>Acrescentar</label><select id="pxa">${optCat("prefixo", 1)}</select></div><p class="small mut">Os prefixos criam-se em Catálogos.</p>
      <div class="row"><button class="btn p" id="ok">Gravar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
      const mostrar = () => {
        $("#pxs", m).innerHTML = sel.map(p => `<span class="pill">${esc(p)} <a href="#" data-tira="${esc(p)}" title="Retirar ${esc(p)}">×</a></span>`).join(" ") || '<span class="mut">sem prefixo</span>';
        $$("[data-tira]", m).forEach(a => { a.onclick = e => { e.preventDefault(); sel = sel.filter(p => p !== a.dataset.tira); mostrar(); }; }); };
      mostrar();
      $("#pxa", m).onchange = e => { if (e.target.value && !sel.includes(e.target.value)) sel.push(e.target.value); e.target.value = ""; mostrar(); };
      $("#ok", m).onclick = () => agir(async () => { await api(`/clientes/${c.id}/prefixos`, {method: "PUT", body: {prefixos: sel}}); fechar(); clientesPrefixos(); }, "Prefixos gravados"); }); }); });
}

// ------------------------------------------------------------ alertas (PE-126)
async function alertasPagina() {
  const as = await api("/alertas");
  $("#main").innerHTML = `<h1>Alertas</h1><p class="sub">Worker ou fila parados, credenciais a expirar, erros, notificações falhadas ou paradas, caixas por ler e orçamento do LLM. O mesmo estado está em /metrics (lacatoni_alertas_ativos).</p>
    <div class="card">${as.length ? as.map(a => `<div style="margin-bottom:8px"><span class="pill ${a.gravidade === "critico" ? "bad" : "warn"}">${a.gravidade === "critico" ? "Crítico" : "Aviso"}</span> ${esc(a.mensagem)}</div>`).join("") : '<div class="empty">Tudo normal.</div>'}</div>`;
}

// ------------------------------------------------------------ utilizadores
const PAPEIS = [["comercial", "Comercial"], ["design", "Design"], ["validador_sku", "Validador de SKU"], ["planeamento", "Planeamento"], ["producao", "Produção"], ["administracao", "Administração"]];
async function utilizadores() {
  const [us, pref] = await Promise.all([api("/utilizadores"), api("/preferencias")]), nomePapel = Object.fromEntries(PAPEIS);
  $("#main").innerHTML = `<div class="top"><div><h1>Utilizadores</h1><p class="sub">Quem entra na app e o que pode fazer. Ninguém se apaga: desativa-se.</p></div><button class="btn p" id="novo">+ Novo utilizador</button></div>
    <div class="card"><table><tr><th>Nome</th><th>Email</th><th>Papéis</th><th></th></tr>
    ${us.map(u => `<tr style="${u.ativo ? "" : "opacity:.5"}"><td>${esc(u.nome)}</td><td class="mono small">${esc(u.email)}</td><td>${u.papeis.map(p => `<span class="pill mut">${esc(nomePapel[p] || p)}</span>`).join(" ") || '<span class="mut">sem papel</span>'}
      ${u.senha ? "" : ' <span class="pill warn">sem palavra-passe</span>'}${u.papeis.includes("administracao") ? (u.dois_fatores ? ' <span class="pill ok">2FA</span>' : ' <span class="pill mut">2FA por configurar</span>') : ""}</td>
      <td class="num nowrap"><button class="btn s" data-eu="${u.id}">Editar</button> <button class="btn s" data-cv="${u.id}">Link de acesso</button>${pref.email_disponivel && u.ativo ? ` <button class="btn s" data-ce="${u.id}">Enviar por email</button>` : ""}${u.dois_fatores ? ` <button class="btn s" data-r2="${u.id}">Repor 2FA</button>` : ""}${u.id === +ME.id ? "" : ` <button class="btn s ${u.ativo ? "d" : ""}" data-au="${u.id}">${u.ativo ? "Desativar" : "Reativar"}</button>`}</td></tr>`).join("")}</table></div>`;
  const mostrarLink = (nome, token) => modal(`<h2>Link de acesso</h2><p class="small">Envia este link a ${esc(nome)}, por exemplo por WhatsApp. Serve uma vez, durante 72 horas, para definir a palavra-passe. Um link novo anula o anterior.</p>
    <input id="link" readonly value="${esc(location.origin + "/#/definir/" + token)}"><div class="row" style="margin-top:12px"><button class="btn p" id="copiar">Copiar</button><button class="btn" data-fechar>Fechar</button></div>`,
    m => { $("#link", m).select(); $("#copiar", m).onclick = () => navigator.clipboard.writeText($("#link", m).value).then(() => toast("Copiado")); });
  const form = u => modal(`<h2>${u ? "Editar utilizador" : "Novo utilizador"}</h2>
    <div class="f"><label>Nome</label><input id="un" value="${u ? esc(u.nome) : ""}" maxlength="120"></div>
    <div class="f"><label>Email</label><input id="ue" type="email" value="${u ? esc(u.email) : ""}" ${u ? "disabled" : ""}></div>
    <div class="f"><label>Papéis</label>${PAPEIS.map(([k, n]) => `<label class="row"><input type="checkbox" class="up" value="${k}" style="width:auto" ${u && u.papeis.includes(k) ? "checked" : ""}> ${n}</label>`).join("")}</div>
    <div class="row"><button class="btn p" id="ok">Gravar</button><button class="btn" data-fechar>Cancelar</button></div>`,
  m => { $("#ok", m).onclick = () => agir(async () => {
    const body = {nome: $("#un", m).value, papeis: $$(".up", m).filter(c => c.checked).map(c => c.value)};
    if (u) await api(`/utilizadores/${u.id}`, {method: "PATCH", body});
    else { const r = await api("/utilizadores", {method: "POST", body: {...body, email: $("#ue", m).value}}); await utilizadores(); return mostrarLink(body.nome, r.convite); }
    fechar(); utilizadores(); }, "Gravado"); });
  $("#novo").onclick = () => form(null);
  $$("[data-eu]").forEach(b => { b.onclick = () => form(us.find(u => u.id === +b.dataset.eu)); });
  $$("[data-cv]").forEach(b => { b.onclick = () => agir(async () => {
    const u = us.find(x => x.id === +b.dataset.cv), r = await api(`/utilizadores/${u.id}/convite`, {method: "POST"}); mostrarLink(u.nome, r.convite); }); });
  $$("[data-ce]").forEach(b => { b.onclick = () => agir(async () => {
    const u = us.find(x => x.id === +b.dataset.ce);
    if (!confirm(`Enviar um link de acesso novo para ${u.email}? O link anterior deixa de servir.`)) return;
    const r = await api(`/utilizadores/${u.id}/convite/email`, {method: "POST"}); toast(`Link enviado para ${r.enviado_para}`); }); });
  $$("[data-r2]").forEach(b => { b.onclick = () => agir(async () => {
    const u = us.find(x => x.id === +b.dataset.r2);
    if (!confirm(`Repor a app autenticadora de ${u.nome}? Terá de a configurar no próximo login.`)) return;
    await api(`/utilizadores/${u.id}/repor-2fa`, {method: "POST"}); utilizadores(); }, "2FA reposto"); });
  $$("[data-au]").forEach(b => { b.onclick = () => agir(async () => {
    const u = us.find(x => x.id === +b.dataset.au);
    await api(`/utilizadores/${u.id}`, {method: "PATCH", body: {ativo: !u.ativo}}); utilizadores(); }, "Atualizado"); });
}
