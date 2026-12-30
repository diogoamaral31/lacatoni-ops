"use strict";
// Revisão das sugestões do interpretador (PE-401 a PE-404). Nada vem escolhido: cada operação pede uma decisão.
// Usa os utilitários de app.js. Tudo o que vem do email passa por esc().

const INTENCAO = {aprovacao: ["Aprovação", "ok"], alteracao: ["Alteração", "warn"], duvida: ["Dúvida", ""], pedido_novo: ["Pedido novo", ""], outro: ["Sem pedido", "mut"]};
const OPERACAO = {acrescentar: "Nova linha", remover: "Remover a linha", alterar_quantidade: "Mudar a quantidade", alterar_tamanho: "Mudar o tamanho", alterar_cor: "Mudar a cor"};
const TIPO_ERRO = {intencao: "Percebeu mal o que o cliente queria", linhas: "Linhas, tamanhos ou cores erradas", quantidades: "Quantidades erradas", proposta_errada: "O email não é desta proposta", outro: "Outro (explica)"};
const ACAO_SUGESTAO = {alteracao: "alteração aplicada", aprovacao: "aprovação registada", duvida: "dúvida registada", sem_acao: "sem nada a fazer", rejeitada: "rejeitada"};

// só em desenvolvimento: um email inventado vai ao LLM e volta como sugestão
function experimentarHtml(propostas) {
  return `<div class="card" id="experimentar"><h2>Experimentar com um email inventado</h2>
    <p class="small mut">Só existe em desenvolvimento. O texto vai para a Google, no plano gratuito: nunca coles um email de um cliente.</p>
    <div class="f"><label for="xp">Proposta a que o cliente responde</label><select id="xp">${propostas.map(p => `<option value="${p.id}">${esc(p.numero)} · ${esc(p.cliente)}</option>`).join("")}</select></div>
    <div class="f"><label for="xt">O que o cliente escreveu</label><textarea id="xt" rows="5" maxlength="8000" placeholder="Boa tarde, afinal são 45 polos XL em vez de 40. O resto está bem."></textarea></div>
    <label class="row small"><input type="checkbox" id="xi" style="width:auto"> Este email é inventado.</label>
    <div class="row" style="margin-top:10px"><button class="btn p" id="xe">Ler com o Gemini</button><span class="small mut" id="xr" role="status"></span></div></div>`;
}
function ligarExperimentar() {
  $("#xe").onclick = async () => {
    const texto = $("#xt").value.trim(), estado = $("#xr"), botao = $("#xe");
    if (!texto) return toast("Escreve o email", true);
    if (!$("#xi").checked) return toast("Confirma que o email é inventado", true);
    botao.disabled = true; estado.textContent = "A ler… pode demorar até um minuto.";
    try {
      const r = await api("/experiencia", {method: "POST", body: {proposta_id: +$("#xp").value, texto, inventado: true}});
      if (r.sugestao_id) location.hash = "#/sugestoes/" + r.sugestao_id;
      else estado.textContent = "Sem sugestão: " + r.motivo;
    } catch (e) { estado.textContent = e.message; } finally { botao.disabled = false; }
  };
}

async function sugestoes() {
  const [itens, propostas] = await Promise.all([api("/sugestoes"), ME.experimentar_llm ? api("/propostas?estado=aguarda_cliente") : []]);
  $("#main").innerHTML = `<h1>Sugestões</h1><p class="sub">O que a app percebeu dos emails dos teus clientes. Nada muda na proposta sem a tua decisão.</p>
    <div class="card">${itens.length ? `<table><tr><th>Proposta</th><th>Cliente</th><th>Leitura</th><th>Email</th><th>Recebido</th></tr>
    ${itens.map(i => `<tr class="link" data-id="${i.id}"><td class="mono">${esc(i.numero)}</td><td>${esc(i.cliente)}</td><td>${pill(i.intent, INTENCAO)}${i.operacoes ? ` <span class="small mut">${i.operacoes} operação(ões)</span>` : ""}</td>
      <td>${esc(i.assunto)}<div class="small mut">${esc(i.remetente)}</div></td><td class="mut">${dt(i.recebida_em)}</td></tr>`).join("")}</table>` : '<div class="empty">Nenhuma sugestão à espera.</div>'}</div>${propostas.length ? experimentarHtml(propostas) : ""}`;
  if (propostas.length) ligarExperimentar();
  $$("tr.link").forEach(r => { r.onclick = () => { location.hash = "#/sugestoes/" + r.dataset.id; }; });
}

function decisaoHtml(tipo, i, valida, editavel) {
  const nome = `${tipo}${i}`, op = (v, t, off) => `<label class="row small nowrap" style="gap:4px"><input type="radio" name="${nome}" value="${v}" style="width:auto" ${off ? "disabled" : ""}> ${t}</label>`;
  return `<div class="row" role="radiogroup" aria-label="Decisão ${i + 1}">${op("aceitar", "Aceitar", !valida)}${editavel ? op("editar", "Editar", false) : ""}${op("rejeitar", "Rejeitar", false)}</div>`;
}
function operacaoHtml(o) {
  const de = o.antes ? `<span class="mono small">${esc(o.antes.artigo)}</span> ${esc(o.antes.cor)} ${esc(o.antes.tamanho)} × ${o.antes.qtd}` : o.linha_key && o.tipo !== "acrescentar" ? `linha ${esc(o.linha_key)}` : "";
  const para = {acrescentar: `${esc(o.cor)} ${esc(o.tamanho)} × ${esc(o.quantidade)}`, remover: "", alterar_quantidade: `× ${esc(o.quantidade)}`, alterar_tamanho: esc(o.tamanho), alterar_cor: esc(o.cor)}[o.tipo];
  const nova = o.tipo === "acrescentar", campo = (id, html) => `<div class="f" style="margin:0">${html.replace("<input", `<input data-c="${id}"`).replace("<select", `<select data-c="${id}"`)}</div>`;
  const campos = [nova || o.tipo === "alterar_cor" ? campo("cor", `<label>Cor</label><input class="mono" maxlength="4" value="${esc(o.cor)}" style="width:90px">`) : "",
    nova || o.tipo === "alterar_tamanho" ? campo("tamanho", `<label>Tamanho</label><select>${optCat("tamanho")}</select>`) : "",
    nova || o.tipo === "alterar_quantidade" ? campo("quantidade", `<label>Quantidade</label><input type="number" min="1" value="${esc(o.quantidade)}" style="width:110px">`) : "",
    nova ? campo("sku_codigo", '<label>Código do artigo (se não for o da proposta)</label><input class="mono" maxlength="15">') : ""].join("");
  return `<div class="op" data-op="${o.indice}"><div><b>${OPERACAO[o.tipo]}</b> ${de}${para ? ` → <b>${para}</b>` : ""}</div>
    ${o.valida ? "" : `<div class="small" style="color:var(--bad)">Não se pode aceitar como está: ${esc(o.motivo)}</div>`}
    ${decisaoHtml("op", o.indice, o.valida, o.tipo !== "remover")}<div class="row editar" hidden>${campos}</div></div>`;
}
function personalizacaoHtml(p) {
  return `<div class="op" data-pe="${p.indice}"><div><b>Personalização</b> ${esc(p.linha_key)}: ${esc(p.codigo)} → <b>${esc(p.valor)}</b></div>
    ${p.valida ? "" : `<div class="small" style="color:var(--bad)">Não se pode aceitar como está: ${esc(p.motivo)}</div>`}
    ${decisaoHtml("pe", p.indice, p.valida, true)}<div class="row editar" hidden><div class="f" style="margin:0"><label>Valor</label><input data-c="valor" maxlength="60" value="${esc(p.valor)}"></div></div></div>`;
}
function lerDecisoes(seletor) {
  return $$(seletor).map(el => {
    const r = $("input[type=radio]:checked", el);
    if (r.value !== "editar") return {acao: r.value};
    const out = {acao: "editar"};
    $$("[data-c]", el).forEach(c => { const v = c.value.trim(); if (v) out[c.dataset.c] = c.dataset.c === "quantidade" ? +v : v; });
    return out;
  });
}

async function sugestao(id) {
  const d = await api("/sugestoes/" + id), m = d.mensagem, aprova = d.acoes.includes("aprovar");
  const botoes = [d.acoes.includes("aplicar") ? '<button class="btn" id="ver">Ver o resultado</button>' : "",
    d.acoes.includes("duvida") ? '<button class="btn p" id="duvida">Registar a dúvida</button>' : "",
    d.acoes.includes("sem_acao") ? '<button class="btn p" id="sem">Não há nada a fazer</button>' : "",
    '<button class="btn d" id="rej">Rejeitar a sugestão</button>'].join("");
  $("#main").innerHTML = `<a href="#/sugestoes" class="small mut">← Sugestões</a>
    <div class="top"><div><h1>${pill(d.intent, INTENCAO)} <a class="mono" href="#/propostas/${d.proposta_id}">${esc(d.numero)}</a></h1><p class="sub">${esc(d.cliente)} · versão ${d.versao_n} (${esc(VERSAO[d.versao_estado][0])})</p></div></div>
    <div class="duas"><div>
      <div class="card"><h2>Email do cliente</h2><div class="small mut">${esc(m.remetente)} · ${dt(m.recebida_em)}${m.autenticada ? "" : ' · <span class="pill warn">remetente não autenticado</span>'}</div>
        <div><b>${esc(m.assunto)}</b></div><div class="email">${esc(m.corpo)}</div>${m.anexos.length ? `<div class="small mut">Anexos: ${m.anexos.map(esc).join(", ")}</div>` : ""}</div>
      <div class="card"><h2>Versão ${d.versao_n}</h2><table><tr><th>Artigo</th><th>Cor</th><th>Tam.</th><th class="num">Qtd</th></tr>
        ${d.linhas.map(l => `<tr><td><span class="mono small">${esc(l.artigo)}</span>${l.personalizacoes.length ? `<div class="small mut">${l.personalizacoes.map(p => esc(p.codigo + ": " + p.valor)).join(" · ")}</div>` : ""}</td><td>${esc(l.cor)}</td><td>${esc(l.tamanho)}</td><td class="num">${l.qtd}</td></tr>`).join("")}</table></div>
    </div><div>
      ${aprova ? `<div class="card" id="cartao-aprovar"><h2>O cliente aprovou?</h2><p class="small">Foi isto que o cliente escreveu:</p><blockquote>${esc(d.excerto)}</blockquote>
        <label class="row small"><input type="checkbox" id="li" style="width:auto"> Li o email e o cliente aprova a versão ${d.versao_n} sem alterações.</label>
        <div class="row" style="margin-top:10px"><button class="btn p" id="aprovar" disabled>Registar a aprovação</button></div></div>` : ""}
      ${d.vetos.length ? `<div class="card warnbox"><b>Não se trata como aprovação:</b><ul>${d.vetos.map(v => `<li>${esc(v)}</li>`).join("")}</ul></div>` : ""}
      ${d.operacoes.length || d.personalizacoes.length ? `<div class="card"><h2>O que mudar</h2>${d.operacoes.map(operacaoHtml).join("")}${d.personalizacoes.map(personalizacaoHtml).join("")}</div>` : ""}
      ${d.problemas.length || d.avisos.length ? `<div class="card warnbox"><b>Atenção:</b><ul>${[...d.problemas, ...d.avisos].map(v => `<li>${esc(v)}</li>`).join("")}</ul></div>` : ""}
      <div class="card"><div class="row">${botoes}</div><div id="resultado"></div></div>
    </div></div>`;
  d.operacoes.forEach(o => { const s = $(`[data-op="${o.indice}"] select[data-c="tamanho"]`); if (s && o.tamanho) s.value = o.tamanho; });
  $$(".op").forEach(el => $$("input[type=radio]", el).forEach(r => { r.onchange = () => { $(".editar", el).hidden = r.value !== "editar"; $("#resultado").innerHTML = ""; }; }));
  $$(".op [data-c]").forEach(c => { c.oninput = () => { $("#resultado").innerHTML = ""; }; });
  const on = (s, fn) => { if ($(s)) $(s).onclick = fn; };
  const seguir = r => { respostaClienteDialog(d, () => { location.hash = "#/propostas/" + d.proposta_id; }); return r; };
  if (aprova) $("#li").onchange = e => { $("#aprovar").disabled = !e.target.checked; };
  on("#aprovar", () => agir(async () => seguir(await api(`/sugestoes/${id}/aprovar`, {method: "POST"})), "Aprovação registada"));
  on("#duvida", () => agir(async () => seguir(await api(`/sugestoes/${id}/duvida`, {method: "POST"})), "Dúvida registada"));
  on("#sem", () => agir(async () => { await api(`/sugestoes/${id}/sem-acao`, {method: "POST"}); location.hash = "#/sugestoes"; }, "Fechada"));
  on("#rej", () => modal(`<h2>Rejeitar a sugestão</h2><p class="sub">A proposta fica como está. O que disseres serve para melhorar a leitura dos emails.</p>
    <div class="f"><label>O que estava errado</label><select id="te">${Object.entries(TIPO_ERRO).map(([k, t]) => `<option value="${k}">${t}</option>`).join("")}</select></div>
    <div class="f"><label>Nota</label><textarea id="mo" maxlength="1000"></textarea></div><div class="row"><button class="btn d" id="ok">Rejeitar</button><button class="btn" data-fechar>Voltar</button></div>`,
    x => { $("#ok", x).onclick = () => agir(async () => { await api(`/sugestoes/${id}/rejeitar`, {method: "POST", body: {tipo_erro: $("#te", x).value, motivo: $("#mo", x).value}}); fechar(); location.hash = "#/sugestoes"; }, "Sugestão rejeitada"); }));
  on("#ver", () => $$(".op").some(el => !$("input[type=radio]:checked", el)) ? toast("Falta decidir: escolhe aceitar, editar ou rejeitar em cada uma", true) : agir(async () => {
    const corpo = {operacoes: lerDecisoes("[data-op]"), personalizacoes: lerDecisoes("[data-pe]"), revisao: d.revisao};
    const r = await api(`/sugestoes/${id}/pre-visualizar`, {method: "POST", body: corpo}), notas = [...r.problemas, ...r.avisos];
    $("#resultado").innerHTML = `${diffHtml(r.diff).replace("O que mudou face à versão anterior", "Como fica a proposta")}
      ${notas.length ? `<div class="warnbox card"><ul>${notas.map(v => `<li>${esc(v)}</li>`).join("")}</ul></div>` : ""}
      ${r.problemas.length ? '<label class="row small"><input type="checkbox" id="vi" style="width:auto"> Vi o que está assinalado e quero aplicar na mesma.</label>' : ""}
      <button class="btn p" id="aplicar" ${r.problemas.length ? "disabled" : ""}>${d.versao_estado === "rascunho" ? "Aplicar ao rascunho" : "Aplicar e criar a versão nova"}</button>`;
    if ($("#vi")) $("#vi").onchange = e => { $("#aplicar").disabled = !e.target.checked; };
    $("#aplicar").onclick = () => agir(async () => seguir(await api(`/sugestoes/${id}/aplicar`, {method: "POST", body: {...corpo, problemas_vistos: r.problemas.length > 0}})), "Alterações aplicadas");
  }));
}

// PE-403: a resposta só sai quando a pessoa carrega em enviar; os valores que não estão na proposta confirmam-se.
async function respostaClienteDialog(d, depois) {
  const cs = await api(`/propostas/${d.proposta_id}/contactos`), de = d.mensagem.remetente.toLowerCase();
  if (!cs.length) return depois();
  modal(`<h2>Responder ao cliente?</h2><p class="sub">A decisão já ficou gravada. A resposta é opcional e segue na mesma conversa de email.</p>
    <div class="f"><label>Destinatário</label><select id="rp">${cs.map(c => `<option value="${esc(c.email)}" ${c.email.toLowerCase() === de ? "selected" : ""}>${esc(c.nome)} · ${esc(c.email)}</option>`).join("")}</select></div>
    <div class="f"><label>Mensagem</label><textarea id="rc" rows="8" maxlength="8000">${esc(d.rascunho)}</textarea></div><div id="rv"></div>
    <div class="row"><button class="btn p" id="re">Enviar a resposta</button><button class="btn" id="rn">Não responder agora</button></div>`, m => {
    let vistos = [];
    $("#rn", m).onclick = () => { fechar(); depois(); };
    $("#rc", m).oninput = () => { vistos = []; $("#rv", m).innerHTML = ""; };
    $("#re", m).onclick = () => agir(async () => {
      const corpo = $("#rc", m).value, {por_confirmar} = await api(`/sugestoes/${d.id}/resposta/verificar`, {method: "POST", body: {corpo}});
      if (por_confirmar.some(v => !vistos.includes(v))) {
        vistos = por_confirmar;
        $("#rv", m).innerHTML = `<div class="card warnbox"><b>Estes valores não estão na proposta:</b> ${por_confirmar.map(v => `<span class="pill warn">${esc(v)}</span>`).join(" ")}<div class="small">Confirma-os e carrega outra vez em enviar, ou corrige o texto.</div></div>`;
        return;
      }
      await api(`/sugestoes/${d.id}/resposta`, {method: "POST", body: {para: $("#rp", m).value, corpo, confirmados: vistos}});
      fechar(); toast("Resposta enviada"); depois();
    });
  });
}

// na página da proposta: as sugestões que teve, e o botão para dizer que uma estava errada (KI5)
async function cartaoSugestoes(pid) {
  const alvo = $("#sugestoes-da-proposta");
  if (!alvo) return;
  const itens = await api(`/propostas/${pid}/sugestoes`);
  if (!itens.length || !document.body.contains(alvo)) return;
  alvo.innerHTML = `<div class="card"><h2>Sugestões dos emails</h2>${itens.map(i => `<div style="margin-bottom:8px">${i.estado === "pendente" ? `<a href="#/sugestoes/${i.id}">Por rever</a>` : esc(ACAO_SUGESTAO[i.acao] || i.estado)}
    <div class="small mut">${esc(i.remetente)} · ${dt(i.recebida_em)}${i.resposta === "enviada" ? " · respondido" : i.resposta === "falhada" ? " · a resposta falhou" : ""}${i.erros ? ` · <span class="pill bad">erro detetado depois</span>` : ""}</div>
    ${i.estado === "aceite" ? `<button class="btn s" data-erro="${i.id}">Erro detetado depois</button>` : ""}</div>`).join("")}</div>`;
  $$("[data-erro]", alvo).forEach(b => { b.onclick = () => modal('<h2>Erro detetado depois</h2><p class="sub">A sugestão foi aceite e afinal estava errada. Descreve o erro: serve para o modelo não o repetir.</p><div class="f"><label>O que estava errado</label><textarea id="de" maxlength="1000"></textarea></div><div class="row"><button class="btn p" id="ok">Registar</button><button class="btn" data-fechar>Cancelar</button></div>',
    m => { $("#ok", m).onclick = () => agir(async () => { await api(`/sugestoes/${b.dataset.erro}/erro`, {method: "POST", body: {descricao: $("#de", m).value}}); fechar(); cartaoSugestoes(pid); }, "Erro registado"); }); });
}
