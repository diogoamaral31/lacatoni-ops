"use strict";
// Triagem (PE-303), importação de CSV (PE-305), avisos (PE-501), indicadores (PE-118) e tamanhos por
// molde (PE-308). Usa os utilitários de app.js. Tudo o que vem de emails e ficheiros passa por esc().

async function paraBase64(ficheiro) {
  const bytes = new Uint8Array(await ficheiro.arrayBuffer());
  let bin = ""; bytes.forEach(x => { bin += String.fromCharCode(x); });
  return btoa(bin);
}

// ------------------------------------------------------------ triagem
const TRIAGEM = {por_triar: "Por triar", filtrada: "Filtradas", descartada: "Descartadas", associada: "Associadas"};
let TRI = "por_triar";

// PE-612: o que o agente leu neste email, e a ligação ao pedido (só aparece a quem o pode abrir)
const CLASSE_AGENTE = {pedido: ["Agente: encomenda", ""], nao_pedido: ["Agente: não é encomenda", "mut"], incerto: ["Agente: na dúvida", "warn"]};
const agenteHtml = p => `<div class="small row" style="margin:4px 0">${p.classe ? pill(p.classe, CLASSE_AGENTE) : '<span class="pill mut">Agente: a ler</span>'}
  <a href="#/pedidos/${p.id}">Abrir o pedido do agente</a></div>`;
async function triagem() {
  const [itens, clientes, propostas] = await Promise.all([api("/triagem?estado=" + TRI), api("/clientes"), api("/propostas")]);
  const meus = propostas.filter(p => p.comercial === ME.nome);
  const opcoesProposta = i => {
    const sugeridas = i.propostas_sugeridas.map(p => p.id);
    return (sugeridas.length ? "" : '<option value="">Escolhe a proposta…</option>') +
      i.propostas_sugeridas.map(p => `<option value="${p.id}">${esc(p.numero)} (sugerida)</option>`).join("") +
      meus.filter(p => !sugeridas.includes(p.id)).map(p => `<option value="${p.id}">${esc(p.numero)} · ${esc(p.cliente)}</option>`).join("");
  };
  const opcoesCliente = i => {
    const sugeridos = i.clientes_sugeridos.map(c => c.id);
    return (sugeridos.length ? "" : '<option value="">Escolhe o cliente…</option>') +
      i.clientes_sugeridos.map(c => `<option value="${c.id}">${esc(c.nome)} (sugerido)</option>`).join("") +
      clientes.filter(c => !sugeridos.includes(c.id)).map(c => `<option value="${c.id}">${esc(c.nome)}</option>`).join("");
  };
  const acoes = i => {
    if (i.estado === "filtrada" || i.estado === "descartada") return `<button class="btn s" data-rec="${i.id}">Recuperar</button>`;
    return `<div class="row"><select data-sp="${i.id}" style="max-width:260px">${opcoesProposta(i)}</select><button class="btn s" data-as="${i.id}">${i.estado === "associada" ? "Mudar de proposta" : "Associar"}</button></div>
      ${i.estado === "por_triar" ? `<div class="row" style="margin-top:8px"><select data-sc="${i.id}" style="max-width:260px">${opcoesCliente(i)}</select><button class="btn s" data-cr="${i.id}">Criar proposta</button>
      <button class="btn s d" data-de="${i.id}">Descartar</button></div>` : ""}`;
  };
  $("#main").innerHTML = `<h1>Triagem</h1><p class="sub">Mensagens que a app não ligou sozinha a uma proposta. As caixas pessoais só aparecem ao dono.</p>
    <div class="tabs">${Object.entries(TRIAGEM).map(([k, n]) => `<span class="tab ${k === TRI ? "on" : ""}" data-t="${k}">${n}</span>`).join("")}</div>
    ${itens.length ? itens.map(i => `<div class="card"><div class="top" style="margin:0 0 6px"><div><h2 style="margin:0">${esc(i.assunto || "(sem assunto)")}</h2>
      <div class="small mut">${esc(i.remetente || "remetente ilegível")} · ${dt(i.recebida_em)}</div></div></div>
      ${i.pedido ? agenteHtml(i.pedido) : ""}
      ${i.aviso ? `<div class="card warnbox small">${esc(i.aviso)}</div>` : ""}${i.filtro ? `<div class="small mut">Filtro: ${esc(i.filtro)}</div>` : ""}
      <details><summary class="small">Ver a mensagem</summary><div style="white-space:pre-wrap;margin:8px 0">${esc(i.corpo)}</div></details>
      ${i.anexos.length ? `<div class="small mut">Anexos: ${i.anexos.map(a => esc(a.nome) + (a.aviso ? ` (${esc(a.aviso)})` : "")).join(", ")}</div>` : ""}
      <div style="margin-top:10px">${acoes(i)}</div></div>`).join("") : '<div class="card empty">Nada aqui.</div>'}`;
  separadores($("#main"), t => { TRI = t.dataset.t; triagem(); });
  const em = (sel, fn) => $$(sel).forEach(b => { b.onclick = () => fn(b); });
  em("[data-as]", b => agir(async () => {
    const pid = +$(`[data-sp="${b.dataset.as}"]`).value;
    if (!pid) throw new Error("Escolhe a proposta");
    await api(`/triagem/${b.dataset.as}/associar`, {method: "POST", body: {proposta_id: pid}}); triagem(); }, "Mensagem associada"));
  em("[data-cr]", b => agir(async () => {
    const cid = +$(`[data-sc="${b.dataset.cr}"]`).value;
    if (!cid) throw new Error("Escolhe o cliente");
    const r = await api(`/triagem/${b.dataset.cr}/proposta`, {method: "POST", body: {cliente_id: cid}});
    location.hash = "#/propostas/" + r.proposta_id; }, "Proposta criada"));
  em("[data-rec]", b => agir(async () => { await api(`/triagem/${b.dataset.rec}/recuperar`, {method: "POST"}); triagem(); }, "Mensagem recuperada"));
  em("[data-de]", b => modal('<h2>Descartar mensagem</h2><div class="f"><label>Motivo (obrigatório)</label><textarea id="mo"></textarea></div><div class="row"><button class="btn d" id="ok">Descartar</button><button class="btn" data-fechar>Voltar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { await api(`/triagem/${b.dataset.de}/descartar`, {method: "POST", body: {motivo: $("#mo", m).value}}); fechar(); triagem(); }, "Mensagem descartada"); }));
}

// ------------------------------------------------------------ importar CSV do cliente
const CAMPOS_CSV = [["artigo", "Artigo"], ["cor", "Cor"], ["tamanho", "Tamanho"], ["quantidade", "Quantidade"], ["nome", "Nome"], ["numero", "Número"]];

function csvDialog(pid, vid, linhas) {
  const skus = [...new Set(linhas.map(l => l.sku).filter(Boolean))];
  const pedidos = [...new Map(linhas.filter(l => l.pedido_artigo_id).map(l => [l.pedido_artigo_id, l.artigo_novo])).entries()];
  modal(`<h2>Importar CSV do cliente</h2><p class="sub">Primeiro vês o que vai ser criado. Os números vêm do ficheiro; nada é adivinhado.</p>
    <div class="f"><label>Ficheiro</label><input id="fi" type="file" accept=".csv,text/csv"></div>
    <div class="row"><div class="f"><label>SKU de referência do artigo (existente)</label><input id="sk" class="mono" list="skus" maxlength="15">
      <datalist id="skus">${skus.map(s => `<option value="${esc(s)}">`).join("")}</datalist></div>
    <div class="f"><label>…ou pedido de artigo novo (ID)</label><input id="pa" inputmode="numeric" list="peds"><datalist id="peds">${pedidos.map(([i, n]) => `<option value="${i}">${esc(n)}</option>`).join("")}</datalist></div></div>
    <div class="row"><div class="f"><label>Cor para linhas sem cor (CCCC)</label><input id="cp" class="mono" maxlength="4"></div><div class="f" id="fa"></div></div>
    <div class="row"><button class="btn p" id="pv">Pré-visualizar</button><button class="btn" data-fechar>Cancelar</button></div><div id="res"></div>`, m => {
    const cores = {};
    let artigo = null;
    const corpo = async () => {
      const f = $("#fi", m).files[0];
      if (!f) throw new Error("Escolhe o ficheiro");
      $$("[data-cor]", m).forEach(i => { if (i.value.trim()) cores[i.dataset.cor] = i.value.trim().toUpperCase(); });
      return {conteudo_base64: await paraBase64(f), cor_padrao: $("#cp", m).value.trim().toUpperCase(), cores, artigo};
    };
    const ver = () => agir(async () => {
      const p = await api(`/versoes/${vid}/csv/pre-visualizar`, {method: "POST", body: await corpo()});
      $("#fa", m).innerHTML = p.artigos.length > 1 ? `<label>Artigo do ficheiro a importar</label><select id="ar"><option value="">Escolhe…</option>${p.artigos.map(a => `<option ${a === artigo ? "selected" : ""}>${esc(a)}</option>`).join("")}</select>` : "";
      if ($("#ar", m)) $("#ar", m).onchange = e => { artigo = e.target.value || null; ver(); };
      if (!p.reconhecido) {
        $("#res", m).innerHTML = `<div class="card warnbox">Não reconheço estas colunas. Indica uma vez o que é cada uma: fica guardado para este cliente.</div>
          ${CAMPOS_CSV.map(([k, n]) => `<div class="f"><label>${n}</label><select data-campo="${k}"><option value="">—</option>${p.cabecalho.map(c => `<option>${esc(c)}</option>`).join("")}</select></div>`).join("")}
          <button class="btn p" id="gm">Guardar colunas</button>`;
        $("#gm", m).onclick = () => agir(async () => {
          const colunas = Object.fromEntries($$("[data-campo]", m).filter(s => s.value).map(s => [s.dataset.campo, s.value]));
          await api(`/versoes/${vid}/csv/mapeamento`, {method: "POST", body: {cabecalho: p.cabecalho, colunas}});
          ver(); }, "Colunas guardadas");
        return;
      }
      const lista = (t, xs) => xs.length ? `<div class="card warnbox small"><b>${t}</b><br>${xs.map(esc).join("<br>")}</div>` : "";
      $("#res", m).innerHTML = `${lista("Linhas com erro (corrige o ficheiro)", p.erros.map(e => `linha ${e.linha}: ${e.motivo}`))}
        ${lista("Tamanhos que não existem no catálogo", p.tamanhos_por_resolver)}${lista("Atenção", p.avisos)}
        ${p.cores_por_resolver.length ? `<div class="card warnbox"><b class="small">Que cor do catálogo é cada uma? (CCCC)</b>${p.cores_por_resolver.map(c => `<div class="row" style="margin-top:6px"><span class="small" style="min-width:160px">${esc(c)}</span><input data-cor="${esc(c === "(sem cor)" ? "" : c)}" class="mono" maxlength="4" style="max-width:90px"></div>`).join("")}<button class="btn s" id="rv" style="margin-top:8px">Atualizar pré-visualização</button></div>` : ""}
        ${p.grupos.length ? `<table><tr><th>Cor</th><th>Tam.</th><th class="num">Qtd</th><th>Personalizações</th></tr>${p.grupos.map(g => `<tr><td class="mono">${esc(g.cor)}</td><td>${esc(g.tamanho)}</td><td class="num">${g.qtd}</td><td class="small">${esc(persTexto(g.personalizacoes))}</td></tr>`).join("")}</table>
        <p class="small mut">${p.grupos.length} linha(s), ${p.unidades} unidade(s).</p><button class="btn p" id="imp">Importar para a versão</button>` : ""}`;
      if ($("#rv", m)) $("#rv", m).onclick = () => { const vazia = $('[data-cor=""]', m); if (vazia && vazia.value) $("#cp", m).value = vazia.value; ver(); };
      if ($("#imp", m)) $("#imp", m).onclick = () => agir(async () => {
        const sku = $("#sk", m).value.trim().toUpperCase(), pa = +$("#pa", m).value;
        const r = await api(`/versoes/${vid}/csv/importar`, {method: "POST", body: {...await corpo(), revisao: REV, sku_codigo: sku || null, pedido_artigo_id: pa || null}});
        REV = r.revisao; fechar(); proposta(pid); }, "Linhas importadas");
    });
    $("#pv", m).onclick = ver;
    $("#fi", m).onchange = () => { $("#res", m).innerHTML = ""; artigo = null; Object.keys(cores).forEach(k => delete cores[k]); };
  });
}

// ------------------------------------------------------------ tamanhos por molde
async function tamanhosDialog(molde) {
  const [todos, atual] = await Promise.all([api("/manutencao/catalogos/tamanho"), api(`/moldes/${molde}/tamanhos`)]);
  modal(`<h2>Tamanhos do molde ${esc(molde)}</h2><p class="sub">Sem nenhum escolhido, o molde não restringe.</p>
    ${todos.filter(t => t.ativo).map(t => `<label style="display:inline-block;margin-right:14px;font-size:14px;color:var(--ink)"><input type="checkbox" style="width:auto" value="${esc(t.codigo)}" ${atual.tamanhos.includes(t.codigo) ? "checked" : ""}> ${esc(t.nome)} <span class="mut mono small">${esc(t.codigo)}</span></label>`).join("")}
    <div class="row" style="margin-top:14px"><button class="btn p" id="ok">Guardar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    $("#ok", m).onclick = () => agir(async () => {
      await api(`/moldes/${molde}/tamanhos`, {method: "PUT", body: {tamanhos: $$("input:checked", m).map(i => i.value)}}); fechar(); }, "Tamanhos guardados");
  });
}

// ------------------------------------------------------------ indicadores
async function kpis() {
  const [ks, faltam] = await Promise.all([api("/kpis"), api("/kpis/por-medir")]);
  const fmt = (v, casas = 1) => v == null ? "—" : Number(v).toLocaleString("pt-PT", {maximumFractionDigits: casas});
  const valor = k => {
    if (k.unidade === "%") return k.extra && k.extra.taxa != null ? fmt(k.extra.taxa * 100) + " %" : "—";
    if (k.unidade === "n") return k.extra ? fmt(k.extra.valor, 0) : "—";
    if (k.unidade === "€") return k.extra && k.extra.eur_por_email != null ? fmt(k.extra.eur_por_email, 4) + " €" : "—";
    return k.p50 == null ? "—" : fmt(k.p50) + (k.unidade ? " " + k.unidade : "");
  };
  const detalhe = k => k.unidade === "%" ? `n = ${k.n}` + (k.extra && k.extra.taxa_errada != null ? ` · erradas ${fmt(k.extra.taxa_errada * 100)} %` : "")
    : k.unidade === "n" ? (k.id === "KP4" ? `última verificação · ${k.n} dia(s) verificados` : `última leitura · ${k.n} leitura(s)`)
    : k.unidade === "min" ? `p50 · p95 ${fmt(k.extra ? k.extra.p95 : null)} min · n = ${k.n}`
    : k.unidade === "€" ? `por email · total ${fmt(k.extra ? k.extra.eur_total : 0, 2)} € · n = ${k.n}` : `p50 · p90 ${fmt(k.p90)} · n = ${k.n}`;
  $("#main").innerHTML = `<h1>KPIs</h1><p class="sub">Calculados no servidor a partir dos factos registados. Durações em horas úteis, exceto as em minutos (relógio).</p><div class="kpis">${ks.map(k => `<div class="card kpi"><span class="pill mut">${esc(k.id)}</span> ${k.amostra_suficiente ? "" : '<span class="pill warn">amostra insuficiente</span>'}
    <h2 style="margin-top:8px">${esc(k.nome)}</h2><b>${valor(k)}</b><div class="small mut">${detalhe(k)} · janela ${k.janela_dias} d</div><div class="small" style="margin-top:6px">Meta: ${esc(k.meta)}</div>
    <div class="small mut">Baseline: ${k.baseline != null ? fmt(k.baseline) : k.baseline_definida ? "não mensurável (meta absoluta)" : "por definir"}
    ${pode("gerir_pipeline") ? ` <a href="#" data-bl="${k.id}">definir</a>` : ""}</div></div>`).join("")}</div>
    <div class="card" style="margin-top:16px"><h2>Ainda por medir</h2><table>${faltam.map(f => `<tr><td class="mono">${esc(f.id)}</td><td>${esc(f.nome)}</td><td class="mut small">${esc(f.motivo)}</td></tr>`).join("")}</table></div>`;
  $$("[data-bl]").forEach(a => { a.onclick = e => { e.preventDefault(); modal(`<h2>Baseline de ${esc(a.dataset.bl)}</h2><div class="f"><label>Valor (vazio = não é mensurável)</label><input id="va" inputmode="decimal"></div>
    <div class="f"><label>Como foi medida (obrigatório)</label><textarea id="no"></textarea></div><div class="row"><button class="btn p" id="ok">Registar</button><button class="btn" data-fechar>Cancelar</button></div>`, m => {
    $("#ok", m).onclick = () => agir(async () => {
      const t = $("#va", m).value.trim().replace(",", "."), n = t === "" ? null : Number(t);
      if (Number.isNaN(n)) throw new Error("O valor tem de ser um número");
      await api(`/kpis/${a.dataset.bl}/baseline`, {method: "POST", body: {valor: n, nota: $("#no", m).value}}); fechar(); kpis(); }, "Baseline registada"); }); }; });
}

// ------------------------------------------------------------ avisos
async function notificacoes() {
  const [avisos, envios, pref] = await Promise.all([api("/inbox"), api("/notificacoes"), api("/preferencias")]);
  $("#main").innerHTML = `<h1>Notificações</h1><p class="sub">Os teus avisos (maquete pedida ou entregue, SKUs por validar, erro no Sage).</p>
    <div class="card">${avisos.length ? `<table>${avisos.map(a => `<tr style="${a.lida ? "opacity:.55" : ""}"><td><b>${esc(a.assunto)}</b><div class="small mut">${esc(a.corpo)}</div></td><td class="mut nowrap">${dt(a.criada_em)}</td><td class="num">${a.lida ? "" : `<button class="btn s" data-li="${a.id}">Marcar como lida</button>`}</td></tr>`).join("")}</table>` : '<div class="empty">Sem avisos entregues.</div>'}</div>
    <div class="card"><h2>Onde queres receber</h2><select id="pc" style="max-width:260px"><option value="app">Na app</option><option value="email">Por email</option></select>
      ${pref.email_disponivel ? "" : '<div class="small mut" style="margin-top:6px">O envio por email ainda não está ligado: até lá os avisos ficam na app.</div>'}</div>
    <div class="card"><h2>Estado do envio</h2>${envios.length ? `<table>${envios.map(n => `<tr><td>${esc(n.assunto)}</td><td class="mut">${dt(n.criada_em)}</td><td>${pill(n.estado, {pendente: ["À espera do worker", "warn"], enviada: ["Entregue", "ok"], falhada: ["Falhou", "bad"]})}</td></tr>`).join("")}</table>` : '<div class="empty">Sem notificações.</div>'}</div>`;
  $("#pc").value = pref.canal;
  $("#pc").onchange = e => agir(async () => { await api("/preferencias", {method: "PUT", body: {canal: e.target.value}}); }, "Preferência guardada");
  $$("[data-li]").forEach(b => { b.onclick = () => agir(async () => { await api(`/inbox/${b.dataset.li}/lida`, {method: "POST"}); notificacoes(); }); });
}

entrar();
