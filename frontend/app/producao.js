"use strict";
// ADR-0006 / PE-210: a fila de encomendas, a carteira de cada área (o que está disponível agora) e o detalhe de uma
// encomenda com o registo e a reversão. Quando tudo está embalado, a proposta fica pronta a faturar.
let AREA = "";
const ORDEM_EST = {em_curso: ["Em curso", ""], concluida: ["Concluída", "ok"], suspensa: ["Suspensa", "mut"]};

async function producaoPagina() {
  const [areas, ordens] = await Promise.all([api("/producao/areas"), api("/producao/ordens")]);
  if (!AREA || !areas.some(a => a.area === AREA)) AREA = (areas.find(a => a.pendentes) || areas[0]).area;
  const cart = await api("/producao/areas/" + AREA), regista = pode("registar_producao"), planeia = pode("planear_producao");
  const emCurso = ordens.filter(o => o.estado === "em_curso"), outras = ordens.filter(o => o.estado !== "em_curso").slice(0, 20);
  const linhaOrdem = o => `<tr class="lk" data-o="${o.id}"><td class="num">${o.estado === "em_curso" ? o.prioridade : ""}</td><td class="mono">${esc(o.numero)} <span class="mut">v${o.versao_n}</span></td>
    <td>${esc(o.cliente)}</td><td>${pill(o.estado, ORDEM_EST)}${o.motivo ? ` <span class="small mut">${esc(o.motivo)}</span>` : ""}</td>
    <td class="num">${o.embaladas} / ${o.pecas}</td><td class="mut">${dt(o.criada_em)}</td>
    ${planeia ? `<td>${o.estado === "em_curso" ? `<input type="number" min="1" class="pos" data-o="${o.id}" value="${o.prioridade}" aria-label="Posição na fila" style="width:70px">` : ""}</td>` : ""}</tr>`;
  $("#main").innerHTML = `<h1>Produção</h1><p class="sub">O que cada área tem para fazer agora, pela ordem da fila. O que se conclui numa área passa logo para a seguinte.</p>
    <div class="tabs">${areas.map(a => `<span class="tab ${a.area === AREA ? "on" : ""}" data-a="${a.area}">${esc(a.nome)}${a.pendentes ? ` · ${a.pendentes}` : ""}</span>`).join("")}</div>
    <div class="card" id="carteira">${cart.length ? `<table><tr><th class="num">Fila</th><th>Encomenda</th><th>Cliente</th><th>Artigo</th><th>Cor</th><th>Tam.</th><th class="num">Feitas</th><th class="num">Disponível</th>${regista ? "<th></th>" : ""}</tr>
      ${cart.map(c => `<tr><td class="num">${c.prioridade}</td><td class="mono"><a href="#/producao/${c.ordem_id}">${esc(c.numero)}</a></td><td>${esc(c.cliente)}</td>
        <td class="mono small">${esc(c.sku || "transferes da encomenda")}</td><td>${esc(c.cor || "")}</td><td>${esc(c.tamanho || "")}</td>
        <td class="num">${c.concluida} / ${c.necessaria}</td><td class="num"><b>${c.disponivel}</b></td>
        ${regista ? `<td style="white-space:nowrap"><input type="number" min="1" max="${c.disponivel}" value="${c.disponivel}" aria-label="Quantidade feita" style="width:70px"> <button class="btn s p" data-c="${c.id}">Concluir</button></td>` : ""}</tr>`).join("")}</table>`
      : '<div class="empty">Nada para fazer nesta área.</div>'}</div>
    <div class="card"><h2>Fila de encomendas</h2>${emCurso.length ? `<table><tr><th class="num">#</th><th>Encomenda</th><th>Cliente</th><th>Estado</th><th class="num">Embaladas</th><th>Criada</th>${planeia ? "<th>Posição</th>" : ""}</tr>
      ${emCurso.map(linhaOrdem).join("")}</table>` : '<div class="empty">Nenhuma encomenda em curso.</div>'}
      ${outras.length ? `<h2 style="margin-top:16px">Concluídas e suspensas</h2><table>${outras.map(linhaOrdem).join("")}</table>` : ""}</div>`;
  $$(".tab[data-a]").forEach(t => { t.onclick = () => { AREA = t.dataset.a; producaoPagina(); }; });
  $$("tr.lk").forEach(t => { t.style.cursor = "pointer"; t.onclick = e => { if (e.target.tagName !== "INPUT") location.hash = "#/producao/" + t.dataset.o; }; });
  $$("#carteira [data-c]").forEach(b => b.onclick = () => agir(async () => {
    const q = +b.parentElement.querySelector("input").value;
    const r = await api(`/producao/operacoes/${b.dataset.c}/concluir`, {method: "POST", body: {qtd: q}});
    await producaoPagina();
    if (r.estado === "a_registar_sage") toast("Encomenda concluída: a proposta está pronta a faturar");
  }, "Registado"));
  $$("input.pos").forEach(i => i.onchange = () => agir(async () => {
    await api(`/producao/ordens/${i.dataset.o}/prioridade`, {method: "POST", body: {posicao: +i.value}}); await producaoPagina(); }, "Fila atualizada"));
}

async function ordemProducao(id) {
  const d = await api("/producao/ordens/" + id), o = d.ordem, regista = pode("registar_producao") && o.estado === "em_curso";
  const itens = [...new Map(d.operacoes.filter(x => x.sku).map(x => [`${x.sku}|${x.tamanho}`, x])).values()];
  const transferes = d.operacoes.find(x => !x.sku);
  $("#main").innerHTML = `<a href="#/producao" class="small mut">← Produção</a>
    <div class="top"><div><h1><span class="mono">${esc(o.numero)}</span> v${o.versao_n} ${pill(o.estado, ORDEM_EST)}</h1>
    <p class="sub">${esc(o.cliente)} · ${o.embaladas} de ${o.pecas} peças embaladas${o.motivo ? " · " + esc(o.motivo) : ""}${pode("ver_proposta") ? ` · <a href="#/propostas/${o.proposta_id}">ver a proposta</a>` : ""}</p></div></div>
    <div class="card"><h2>Por artigo e área</h2><table><tr><th>Artigo</th><th>Cor</th><th>Tam.</th><th>Áreas (feitas / precisas)</th></tr>
      ${itens.map(i => `<tr><td class="mono small">${esc(i.sku)}</td><td>${esc(i.cor || "")}</td><td>${esc(i.tamanho || "")}</td><td class="small">${d.operacoes
        .filter(x => x.sku === i.sku && x.tamanho === i.tamanho).map(x => `<span class="pill ${x.concluida === x.necessaria ? "ok" : x.disponivel ? "warn" : "mut"}">${esc(x.area.replaceAll("_", " "))} ${x.concluida}/${x.necessaria}</span>`).join(" ")}</td></tr>`).join("")}
      ${transferes ? `<tr><td colspan="3">Transferes da encomenda</td><td><span class="pill ${transferes.concluida === transferes.necessaria ? "ok" : "warn"}">${transferes.concluida}/${transferes.necessaria}</span></td></tr>` : ""}</table></div>
    <div class="card"><h2>Registos</h2>${d.movimentos.length ? `<table><tr><th>Quando</th><th>Área</th><th>Tam.</th><th class="num">Qtd</th><th>Quem</th><th>Motivo</th>${regista ? "<th></th>" : ""}</tr>
      ${d.movimentos.map(m => `<tr style="${m.revertido ? "opacity:.5" : ""}"><td class="mut">${dt(m.em)}</td><td>${esc(m.area.replaceAll("_", " "))}</td><td>${esc(m.tamanho || "")}</td>
        <td class="num">${m.qtd}</td><td>${esc(m.autor)}</td><td class="small">${esc(m.motivo || "")}</td>
        ${regista ? `<td>${m.qtd > 0 && !m.revertido ? `<button class="btn s" data-r="${m.id}">Reverter</button>` : ""}</td>` : ""}</tr>`).join("")}</table>`
      : '<div class="empty">Ainda nada registado.</div>'}</div>`;
  $$("[data-r]").forEach(b => b.onclick = () => modal('<h2>Reverter o registo</h2><p class="sub">Fica no histórico, com o motivo. Se as peças já seguiram para a área seguinte, reverte primeiro lá.</p><div class="f"><label>Motivo (obrigatório)</label><textarea id="m"></textarea></div><div class="row"><button class="btn d" id="ok">Reverter</button><button class="btn" onclick="fechar()">Voltar</button></div>',
    dlg => { $("#ok", dlg).onclick = () => agir(async () => {
      await api(`/producao/movimentos/${b.dataset.r}/reverter`, {method: "POST", body: {motivo: $("#m", dlg).value}}); fechar(); await ordemProducao(id); }, "Revertido"); }));
}
