"use strict";
// Pedidos do agente (ADR-0007, PE-608 e PE-611). O agente lê o email e prepara um rascunho; a proposta e os pedidos à
// Design só nascem quando o comercial confirma. Usa os utilitários de app.js. Tudo o que vem do email passa por esc().

const PEDIDO = {por_classificar: ["A ler o email", "mut"], por_resolver: ["A preparar", "mut"], rascunho_pronto: ["Para rever", "warn"],
  confirmado: ["Confirmado", "ok"], nao_pedido: ["Não é pedido", "mut"], descartado: ["Descartado", "mut"], falhou: ["Falhou", "bad"]};
const A_TRABALHAR = ["por_classificar", "por_resolver"];
const DECISAO = {existente: ["Artigo existente", "ok"], novo: ["Artigo novo", "warn"], por_decidir: ["Por decidir", "bad"]};
const ORIGEM_PRECO = {tabela: "Preço da tabela.", praticado: '<span class="pill warn">Sugestão</span> O último preço praticado deste artigo (a tabela não tem): confirma ou muda.', humano: "Escrito por ti."};
const POR_TRATAR = [...A_TRABALHAR, "rascunho_pronto"];
// PE-609: depois de confirmado, a fase da proposta (calculada das maquetes e do envio)
const FASE = {aguarda_maquete: ["À espera das maquetes", "warn"], pronta_a_enviar: ["Pronta a enviar", "ok"],
  enviada: ["Enviada ao cliente", "mut"], cancelada: ["Proposta cancelada", "mut"]};
const porTratar = i => POR_TRATAR.includes(i.estado) || i.fase?.fase === "pronta_a_enviar";
const faseHtml = f => pill(f.fase, FASE) + (f.fase === "aguarda_maquete" ? ` <span class="small mut">${f.entregues} de ${f.maquetes}</span>` : "");
const dia = iso => new Date(iso + "T12:00:00").toLocaleDateString("pt-PT");
let FILTRO_PEDIDOS = "por_tratar";
const visivel = () => document.visibilityState === "visible";      // sem polling com o separador escondido
const VIA = {contacto: "pelo contacto de quem escreveu", dominio: "sugerido pelo domínio de quem escreveu: confirma", humano: "escolhido por ti"};

async function pedidos() {
  const todos = await api("/pedidos"), outros = !pode("confirmar_pedido");
  const itens = FILTRO_PEDIDOS === "todos" ? todos : todos.filter(porTratar);
  const filtro = (v, t) => `<button class="btn s" data-filtro="${v}" aria-pressed="${FILTRO_PEDIDOS === v}">${t}</button>`;
  $("#main").innerHTML = `<h1>Pedidos</h1><p class="sub">Emails que o agente leu como encomendas. Revês o rascunho e confirmas: a proposta e os pedidos de maquete só nascem aí.</p>
    <div class="row" role="group" aria-label="Que pedidos mostrar" style="margin-bottom:10px">${filtro("por_tratar", "Por tratar")}${filtro("todos", `Todos (${todos.length})`)}</div>
    <div class="card">${itens.length ? `<table><tr><th>Recebido</th><th>Email</th><th>Cliente</th><th class="num">Linhas</th><th>Estado</th>${outros ? "<th>Comercial</th>" : ""}</tr>
    ${itens.map(i => `<tr class="link" data-id="${i.id}"><td class="mut nowrap">${dt(i.recebida_em)}</td><td><a href="#/pedidos/${i.id}">${esc(i.assunto)}</a><div class="small mut">${esc(i.remetente)}</div></td>
      <td>${i.cliente ? esc(i.cliente) : '<span class="mut">por escolher</span>'}</td><td class="num">${i.linhas}</td><td>${i.fase ? faseHtml(i.fase) : pill(i.estado, PEDIDO)}</td>${outros ? `<td>${esc(i.comercial)}</td>` : ""}</tr>`).join("")}</table>`
      : '<div class="empty">Ainda não há pedidos. Quando chegar um email com uma encomenda, o rascunho aparece aqui.</div>'}</div>`;
  linhasLigacao("#/pedidos/");
  $$("[data-filtro]").forEach(b => { b.onclick = () => { FILTRO_PEDIDOS = b.dataset.filtro; pedidos(); }; });
  if (todos.some(i => A_TRABALHAR.includes(i.estado))) POLL = setInterval(() => { if (visivel() && location.hash === "#/pedidos") rota(); }, 5000);
}

function linhaPedidoHtml(l) {
  const n = l.ordem, cands = l.candidatos || [];
  const escreveu = [l.molde_texto, l.malha_texto, (l.cores_texto || []).join(" e "), l.personalizacao].filter(Boolean).map(esc).join(" · ");
  const q = Object.fromEntries((l.quantidades || []).filter(x => x.codigo).map(x => [x.codigo, x.quantidade]));
  const semCodigo = (l.quantidades || []).filter(x => !x.codigo).map(x => `${esc(x.tamanho)} × ${x.quantidade}`);
  const radio = (v, t) => `<label class="row small nowrap" style="gap:4px"><input type="radio" name="dec${n}" value="${v}" style="width:auto" ${l.decisao === v ? "checked" : ""}> ${t}</label>`;
  return `<div class="op" data-ordem="${n}">
    <div class="row" style="justify-content:space-between"><b>Linha ${n}${l.descricao ? ` · ${esc(l.descricao)}` : ""}</b>${pill(l.decisao, DECISAO)}</div>
    ${escreveu ? `<div class="small mut">O cliente escreveu: ${escreveu}</div>` : ""}
    <div class="row" role="radiogroup" aria-label="Linha ${n}: que artigo é">${radio("existente", "Artigo existente")}${radio("novo", "Artigo novo (pede a maquete à Design)")}</div>
    <div class="existente" ${l.decisao === "novo" ? "hidden" : ""}>
      <div class="f"><label for="sku${n}">Código do artigo, sem o tamanho</label><input id="sku${n}" class="mono" maxlength="13" list="cands${n}" value="${esc(l.sku_codigo || "")}" data-c="sku_codigo" style="max-width:220px">
        <datalist id="cands${n}">${cands.map(c => `<option value="${esc(c)}">`).join("")}</datalist>
        ${cands.length ? `<div class="small mut">Parecidos no catálogo: ${cands.map(c => `<span class="mono">${esc(c)}</span>`).join(", ")}</div>` : ""}</div></div>
    <div class="novo" ${l.decisao === "novo" ? "" : "hidden"}>
      <div class="row"><div class="f"><label for="mo${n}">Molde</label><select id="mo${n}" data-c="molde">${optCat("molde", true)}</select></div>
        <div class="f"><label for="ma${n}">Malha</label><select id="ma${n}" data-c="malha">${optCat("malha", true)}</select></div>
        <div class="f"><label for="co${n}">Cores (ex.: AZBR)</label><input id="co${n}" class="mono" maxlength="4" style="width:90px" value="${esc(l.cor || "")}" data-c="cor"></div></div>
      ${cands.length ? `<div class="f"><label for="mn${n}">Porque nenhum dos parecidos serve</label><input id="mn${n}" maxlength="500" value="${esc(l.motivo_nao_reutilizar || "")}" data-c="motivo_nao_reutilizar"></div>` : ""}
      <div class="f"><label for="br${n}">Briefing para a Design</label><textarea id="br${n}" rows="7" maxlength="4000" data-c="briefing">${esc(l.briefing || "")}</textarea></div></div>
    <div class="f"><span class="lbl">Quantidades por tamanho</span><div class="row">${CAT.tamanho.map(t => `<label class="small qtd">${esc(t.nome)}<input type="number" min="0" max="100000" data-t="${esc(t.codigo)}" value="${q[t.codigo] ?? ""}" aria-label="Linha ${n}, tamanho ${esc(t.nome)}"></label>`).join("")}</div>
      ${semCodigo.length ? `<div class="small" style="color:var(--bad)">Tamanhos que o catálogo não tem: ${semCodigo.join(", ")}</div>` : ""}</div>
    <div class="f"><label for="pr${n}">Preço unitário (€)</label><div class="row"><input id="pr${n}" type="number" min="0.01" step="0.01" style="width:120px" value="${esc(l.preco_unit ?? "")}" data-c="preco_unit">
      <span class="small mut">${l.preco_unit === null ? "Sem preço na tabela: escreve-o." : ORIGEM_PRECO[l.preco_origem] || ""}</span></div></div>
  </div>`;
}

// só o que mudou: um preço da tabela que não se tocou continua a ser da tabela
function lerLinha(el, l) {
  const out = {ordem: l.ordem}, val = s => ($(s, el)?.value || "").trim();
  const sku = val("[data-c=sku_codigo]").toUpperCase(), marcado = $(`input[name=dec${l.ordem}]:checked`, el)?.value;
  const dec = marcado || (sku && l.decisao === "por_decidir" ? "existente" : l.decisao);
  if (dec !== l.decisao) out.decisao = dec;
  if (dec === "existente" && sku && sku !== (l.sku_codigo || "")) out.sku_codigo = sku;
  if (dec === "novo") {
    for (const c of ["molde", "malha"]) { const v = val(`[data-c=${c}]`); if (v && v !== (l[c] || "")) out[c] = v; }
    const cor = val("[data-c=cor]").toUpperCase(); if (cor && cor !== (l.cor || "")) out.cor = cor;
    for (const c of ["motivo_nao_reutilizar", "briefing"]) { const e = $(`[data-c=${c}]`, el); if (e && e.value.trim() !== (l[c] || "").trim()) out[c] = e.value.trim(); }
  }
  const qs = $$("[data-t]", el).filter(i => +i.value > 0).map(i => ({codigo: i.dataset.t, quantidade: +i.value}));
  const chave = xs => xs.map(x => `${x.codigo}:${x.quantidade}`).sort().join(",");
  if (qs.length && chave(qs) !== chave((l.quantidades || []).filter(x => x.codigo))) out.quantidades = qs;
  const preco = val("[data-c=preco_unit]"); if (preco && Number(preco) !== Number(l.preco_unit)) out.preco_unit = preco;
  return out;
}

// o que a confirmação cria, a partir do rascunho gravado
function resumoHtml(d) {
  if (!d.pode_editar || !d.linhas.length) return "";
  const qtd = l => (l.quantidades || []).reduce((s, q) => s + (q.codigo ? q.quantidade : 0), 0);
  const total = d.linhas.reduce((s, l) => s + qtd(l) * Number(l.preco_unit || 0), 0), novos = d.linhas.filter(l => l.decisao === "novo").length;
  return `<div class="card small" id="resumo"><b>Ao confirmar, crias em teu nome:</b><ul>
    <li>a proposta para ${d.cliente ? esc(d.cliente) : "o cliente que escolheres"}, com ${d.linhas.length} artigo(s) e ${d.linhas.reduce((s, l) => s + qtd(l), 0)} peças (${eur(total)});</li>
    ${novos ? `<li>${novos} pedido(s) de maquete à Design, com o briefing de cada artigo novo.</li>` : "<li>nenhum pedido à Design: os artigos já existem.</li>"}</ul>
    <div class="mut">Conta com o que está gravado: o que mudares agora entra quando confirmares.</div></div>`;
}

function rascunhoHtml(d, clientes) {
  const via = d.cliente_id && d.cliente_via ? `<div class="small mut">Cliente ${VIA[d.cliente_via] || ""}.</div>` : "";
  const prazo = d.prazo ? ` → <b>${dia(d.prazo)}</b> <span class="small mut">(a Design recebe esta data)</span>`
    : ' <span class="small mut">(não percebi uma data: a Design recebe só o texto)</span>';
  const notas = [d.prazo_texto ? `<div><b>Prazo pedido:</b> ${esc(d.prazo_texto)}${prazo}</div>` : "", d.notas_design ? `<div><b>Notas para a Design:</b> ${esc(d.notas_design)}</div>` : ""].join("");
  return `<div class="card"><h2>Rascunho ${pill(d.estado, PEDIDO)}</h2>
      ${d.classe === "incerto" || d.motivo ? `<div class="warnbox card small">${esc(d.motivo || "O agente não tem a certeza de que é um pedido.")}</div>` : ""}
      <fieldset class="limpo" ${d.pode_editar ? "" : "disabled"}>
      <div class="f"><label for="cli">Cliente</label><select id="cli"><option value="">— escolhe o cliente —</option>${clientes.map(c => `<option value="${c.id}" ${c.id === d.cliente_id ? "selected" : ""}>${esc(c.nome)}</option>`).join("")}</select>${via}</div>
      ${notas ? `<div class="small" style="margin-bottom:10px">${notas}</div>` : ""}
      ${d.linhas.length ? d.linhas.map(linhaPedidoHtml).join("") : '<div class="empty">O agente não encontrou linhas neste email.</div>'}
      </fieldset>
      ${resumoHtml(d)}
      ${d.bloqueios.length ? `<div class="card warnbox" role="status"><b>Antes de confirmar:</b><ul>${d.bloqueios.map(b => `<li>${esc(b)}</li>`).join("")}</ul></div>` : ""}
      <div class="row" style="margin-top:10px">${d.pode_editar ? '<button class="btn p" id="confirmar">Confirmar e criar a proposta</button><button class="btn" id="guardar">Guardar</button>' : ""}
        ${d.pode_descartar ? '<button class="btn d" id="descartar">Descartar</button>' : ""}</div>
      <p class="small mut">Lido por ${esc(d.modelo || "—")}. A proposta fica em teu nome; o envio ao cliente continua a ser feito por ti.</p></div>`;
}

function confirmadoHtml(d) {
  const f = d.fase, falta = f ? f.maquetes - f.entregues : 0;
  const texto = !f ? "" : {
    aguarda_maquete: `A Design ainda tem ${falta} de ${f.maquetes} ${f.maquetes === 1 ? "maquete" : "maquetes"} por entregar. Avisamos-te quando chegar a última.`,
    pronta_a_enviar: "Já chegaram as maquetes. Revê a proposta e envia-a ao cliente.",
    enviada: "A proposta foi enviada ao cliente.", cancelada: "A proposta foi cancelada."}[f.fase] || "";
  return `<p>Proposta <a href="#/propostas/${d.proposta_id}">${esc(d.proposta_numero || "")}</a> ${f ? faseHtml(f) : ""}</p>
    ${texto ? `<p>${texto}</p>` : ""}<p><a class="btn ${f && f.fase === "pronta_a_enviar" ? "p" : ""}" href="#/propostas/${d.proposta_id}">Abrir a proposta</a></p>`;
}

async function pedido(id) {
  const [d, clientes] = await Promise.all([api("/pedidos/" + id), api("/clientes")]), m = d.mensagem || {};
  const email = `<div class="card"><h2>Email</h2><div class="small mut">${esc(m.remetente)} · ${dt(m.recebida_em)}</div><div><b>${esc(m.assunto)}</b></div>
    <div class="email">${m.corpo === null || m.corpo === undefined ? '<span class="mut">O texto já foi apagado pela retenção.</span>' : esc(m.corpo)}</div></div>`;
  let direita;
  if (A_TRABALHAR.includes(d.estado)) {
    direita = `<div class="card" role="status"><h2>${pill(d.estado, PEDIDO)}</h2><p>O agente está a ler o email e a preparar o rascunho. Esta página atualiza sozinha.</p></div>`;
  } else if (d.estado === "rascunho_pronto") {
    direita = rascunhoHtml(d, clientes);
  } else {
    direita = `<div class="card"><h2>${pill(d.estado, PEDIDO)}</h2>
      ${d.estado === "confirmado" ? confirmadoHtml(d) : ""}
      ${d.estado === "nao_pedido" ? "<p>O agente acha que este email não é uma encomenda. Continua na triagem, para o tratares como de costume.</p>" : ""}
      ${d.motivo && d.estado !== "nao_pedido" ? `<p>${esc(d.motivo)}</p>` : ""}
      ${d.pode_descartar ? '<div class="row"><button class="btn d" id="descartar">Descartar</button></div>' : ""}</div>`;
  }
  $("#main").innerHTML = `<a href="#/pedidos" class="small mut">← Pedidos</a>
    <div class="top"><div><h1>${esc(m.assunto || "Pedido")}</h1><p class="sub">${d.cliente ? esc(d.cliente) : "Cliente por escolher"}</p></div></div>
    <div class="duas"><div>${email}</div><div>${direita}</div></div>`;
  if (A_TRABALHAR.includes(d.estado)) {
    POLL = setInterval(async () => { if (!visivel()) return; try { if ((await api(`/pedidos/${id}/estado`)).estado !== d.estado) rota(); } catch { clearInterval(POLL); } }, 3000);
  }
  d.linhas.forEach(l => {
    const el = $(`.op[data-ordem="${l.ordem}"]`);
    if (!el) return;
    for (const c of ["molde", "malha"]) if (l[c]) $(`[data-c=${c}]`, el).value = l[c];
    $$("input[type=radio]", el).forEach(r => { r.onchange = () => { $(".existente", el).hidden = r.value !== "existente"; $(".novo", el).hidden = r.value !== "novo"; }; });
  });
  const ler = () => {
    const corpo = {linhas: d.linhas.map(l => lerLinha($(`.op[data-ordem="${l.ordem}"]`), l)).filter(x => Object.keys(x).length > 1)};
    const cli = +$("#cli").value;
    if (cli && cli !== d.cliente_id) corpo.cliente_id = cli;
    return corpo.linhas.length || corpo.cliente_id ? corpo : null;
  };
  const gravar = async () => { const corpo = ler(); return corpo ? (await api(`/pedidos/${id}/rascunho`, {method: "PUT", body: {...corpo, revisao: d.revisao}})).revisao : d.revisao; };
  const recarregar = e => { if (e.status === 409 || e.status === 422) rota(); throw e; };
  if ($("#guardar")) $("#guardar").onclick = () => agir(async () => { await gravar().catch(recarregar); rota(); }, "Rascunho guardado");
  if ($("#confirmar")) $("#confirmar").onclick = () => agir(async () => {
    $("#confirmar").disabled = true;
    try {
      const revisao = await gravar();
      const r = await api(`/pedidos/${id}/confirmar`, {method: "POST", body: {revisao}});
      location.hash = "#/propostas/" + r.proposta_id;
    } catch (e) { if ($("#confirmar")) $("#confirmar").disabled = false; recarregar(e); }
  }, "Proposta criada. Os artigos novos já estão na Design.");
  if ($("#descartar")) $("#descartar").onclick = () => modal(`<h2>Descartar o pedido</h2><p class="sub">O agente deixa este email. O email continua na triagem, para o tratares à mão.</p>
    <div class="f"><label for="mo">Porquê</label><input id="mo" maxlength="500" placeholder="ex.: pede só catálogos"></div>
    <div class="row"><button class="btn d" id="ok">Descartar</button><button class="btn" data-fechar>Voltar</button></div>`, x => {
    $("#ok", x).onclick = () => agir(async () => {
      await api(`/pedidos/${id}/descartar`, {method: "POST", body: {revisao: d.revisao, motivo: $("#mo", x).value.trim()}});
      fechar(); location.hash = "#/pedidos";
    }, "Pedido descartado");
  });
}
