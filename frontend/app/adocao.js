"use strict";
// PE-124: arranque do piloto (propostas em curso), uso por semana e página de ajuda.
const pct = x => x === null ? "—" : Math.round(x * 100) + " %";

async function arranque() {
  const d = await api("/adocao");
  $("#main").innerHTML = `<h1>Arranque do piloto</h1><p class="sub">Traz para a app as propostas que já estavam em curso e acompanha o uso por semana.</p>
    <div class="card"><h2>Importar propostas em curso</h2>
      <p class="small mut">Uma linha por artigo; as linhas com a mesma <b>referencia</b> formam uma proposta, que entra como v1 em rascunho.
      <b>cliente</b>: código do Sage ou nome. <b>comercial</b>: email na app. <b>artigo</b>: código de 15 caracteres. Se o artigo for novo, deixa-o vazio e preenche
      <b>descricao</b>, <b>cor</b> (por exemplo AZBR) e <b>tamanho</b>. Para deixar uma proposta de fora, escreve o motivo em <b>fora</b>.
      As personalizações não se importam: juntam-se depois, na proposta.</p>
      <p><a href="modelo-propostas-em-curso.csv" download>Descarregar o modelo</a></p>
      <div class="row"><input type="file" id="fi" accept=".csv,text/csv" style="max-width:280px"><button class="btn" id="pv">Pré-visualizar</button><button class="btn p" id="imp" disabled>Importar</button></div>
      <div id="out" style="margin-top:12px"></div></div>
    <div class="card" id="feitas"><h2>Propostas tratadas</h2>${d.tratadas.length ? `<table><tr><th>Referência</th><th>Cliente</th><th>Comercial</th><th>Resultado</th><th>Quando</th></tr>
      ${d.tratadas.map(t => `<tr><td class="mono">${esc(t.referencia)}</td><td>${esc(t.cliente)}</td><td>${esc(t.comercial || "—")}</td>
      <td>${t.proposta_id ? `<a href="#/propostas/${t.proposta_id}">${esc(t.numero)}</a>` : `<span class="pill mut">de fora</span> ${esc(t.motivo)}`}</td><td class="mut">${dt(t.em)} · ${esc(t.por)}</td></tr>`).join("")}</table>`
      : '<div class="empty">Ainda nenhuma.</div>'}</div>
    <div class="card" id="uso"><h2>Uso por semana</h2><p class="small mut">Propostas criadas na app a dividir pelos pedidos de clientes recebidos por todos os canais. As importadas não contam.</p>
      <table><tr><th>Semana de</th><th class="num">Criadas na app</th><th>Por comercial</th><th>Pedidos recebidos</th><th class="num">Uso</th></tr>
      ${d.uso.map(s => `<tr><td>${s.semana.split("-").reverse().join("/")}</td><td class="num">${s.criadas}</td><td class="small">${Object.entries(s.por_comercial).map(([n, q]) => `${esc(n)}: ${q}`).join(" · ") || "—"}</td>
      <td style="white-space:nowrap"><input type="number" min="0" aria-label="Pedidos recebidos na semana" value="${s.pedidos ?? ""}" style="width:90px"> <button class="btn s" data-s="${s.semana}">Gravar</button></td>
      <td class="num">${pct(s.taxa)}</td></tr>`).join("")}</table></div>`;
  let ficheiro = null;                   // o que se pré-visualizou é o que se importa
  $("#fi").onchange = () => { $("#imp").disabled = true; $("#out").innerHTML = ""; };
  $("#pv").onclick = () => agir(async () => {
    const f = $("#fi").files[0]; if (!f) throw new Error("Escolhe um ficheiro");
    $("#imp").disabled = true; $("#out").innerHTML = "";
    ficheiro = {conteudo_base64: await paraBase64(f)};
    const r = await api("/adocao/pre-visualizar", {method: "POST", body: ficheiro});
    $("#imp").disabled = !r.propostas.length;
    $("#out").innerHTML = (r.erros.length ? `<div class="banner" style="background:color-mix(in srgb,var(--bad) 14%,transparent);color:var(--bad)">${r.erros.map(e => `linha ${e.linha}: ${esc(e.motivo)}`).join("<br>")}</div>` : "")
      + (r.por_tratar.length ? `<p class="small">Não entram enquanto não forem corrigidas: ${r.por_tratar.map(esc).join(", ")}.</p>` : "")
      + (r.ja_tratadas.length ? `<p class="small mut">Já tratadas, ficam como estão: ${r.ja_tratadas.map(esc).join(", ")}.</p>` : "")
      + (r.propostas.length ? `<table><tr><th>Referência</th><th>Cliente</th><th>Comercial</th><th class="num">Linhas</th><th class="num">Unidades</th><th class="num">Total</th></tr>
        ${r.propostas.map(p => `<tr><td class="mono">${esc(p.referencia)}</td><td>${esc(p.cliente)}</td>${p.fora ? `<td colspan="4"><span class="pill mut">de fora</span> ${esc(p.fora)}</td>`
          : `<td>${esc(p.comercial)}</td><td class="num">${p.linhas}</td><td class="num">${p.unidades}</td><td class="num">${eur(p.total)}</td>`}</tr>`).join("")}</table>` : ""); });
  $("#imp").onclick = () => agir(async () => {
    $("#imp").disabled = true;
    const r = await api("/adocao/importar", {method: "POST", body: ficheiro}); await arranque();
    toast(`${r.criadas} proposta${r.criadas === 1 ? " criada" : "s criadas"}, ${r.fora} de fora, ${r.por_tratar.length} por corrigir`); });
  $$("#uso [data-s]").forEach(b => b.onclick = () => agir(async () => {
    const v = b.parentElement.querySelector("input").value; if (v === "") throw new Error("Escreve o número de pedidos");
    await api("/adocao/pedidos", {method: "PUT", body: {semana: b.dataset.s, pedidos: +v}}); await arranque(); }, "Semana gravada"));
}

async function ajuda() {
  const {suporte} = await api("/ajuda");
  $("#main").innerHTML = `<h1>Ajuda</h1><p class="sub">Como levar um pedido do cliente até à aprovação.</p>
    <div class="card" id="suporte"><h2>Dúvidas durante o piloto</h2>${suporte ? esc(suporte) : "O contacto de suporte ainda não está definido. Fala com a administração."}</div>
    <div class="card"><h2>Uma proposta, passo a passo</h2><ol>
      <li><b>Cria a proposta.</b> Em Propostas, «+ Nova proposta», e escolhe o cliente.</li>
      <li><b>Junta as linhas.</b> «+ Adicionar linha» para um artigo, «Grelha cor × tamanho» para vários tamanhos, ou «Importar CSV» para a lista que o cliente mandou.</li>
      <li><b>O artigo não existe?</b> Em Artigos, pesquisa primeiro. Se não houver nada parecido, «Pedir artigo novo».</li>
      <li><b>Pede a maquete</b> ao Design, para cada artigo novo. Recebes um aviso quando estiver entregue.</li>
      <li><b>Envia.</b> «Enviar ao cliente» mostra o que vai seguir antes de confirmares. Uma versão enviada já não se altera.</li>
      <li><b>Regista a resposta</b> em «Registar resposta do cliente». Se o cliente pedir mudanças, abre-se a versão seguinte e a anterior fica guardada.</li>
      <li><b>Depois da aprovação</b>, «Gerar SKUs» cria os códigos dos artigos novos, que outra pessoa valida.</li></ol></div>
    <div class="card"><h2>Durante o piloto</h2><ul>
      <li>Cada pedido novo começa na app. Não mantenhas a mesma proposta também no Excel.</li>
      <li>As propostas que já tinhas em curso aparecem como v1 em rascunho: confirma as linhas e junta as personalizações antes de enviar.</li>
      <li>Se algo correr mal, diz o número da proposta (LAC-P-…) e o que estavas a fazer.</li></ul></div>`;
}
