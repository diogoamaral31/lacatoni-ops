"use strict";
// PE-202/208: quem pode escrever artigos no Sage (o programa "escritor", na rede da Lacatoni) e o que falhou de vez.
async function sagePagina() {
  const [ds, fs] = await Promise.all([api("/bridge/dispositivos"), api("/bridge/falhados")]);
  const ativo = ds.find(d => !d.revogado_em), antigos = ds.filter(d => d.revogado_em).slice(0, 5);
  $("#main").innerHTML = `<h1>Sage</h1><p class="sub">O escritor cria no Sage os artigos novos das propostas prontas a faturar. As faturas continuam a ser feitas por uma pessoa.</p>
    <div class="card"><h2>Artigos que falharam</h2>${fs.length ? `<p class="small">Resolve a causa no Sage e carrega em Repetir. É seguro: o escritor vê primeiro se o artigo já existe.</p>
      <table><tr><th>Artigo</th><th>Causa</th><th>Propostas paradas</th><th>Desde</th><th></th></tr>${fs.map(f => `<tr><td class="mono">${esc(f.referencia)}</td><td>${esc(f.erro)}</td>
        <td>${f.propostas.map(p => `<a class="mono" href="#/propostas/${p.id}">${esc(p.numero)}</a>`).join(" ") || '<span class="mut">nenhuma</span>'}</td><td class="mut nowrap">${dt(f.falhou_em)}</td>
        <td class="num">${f.repetivel ? `<button class="btn s p" data-rep="${f.id}">Repetir</button>` : '<span class="small mut">conferir à mão no Sage</span>'}</td></tr>`).join("")}</table>`
      : '<div class="empty">Nada falhou.</div>'}</div>
    <div class="card"><h2>Escritor</h2>${ativo ? `<p><b>${esc(ativo.nome)}</b> · último sinal: ${ativo.heartbeat_em ? dt(ativo.heartbeat_em) : "ainda nenhum"} · o token vale até ${dt(ativo.expira_em)}</p>
        <button class="btn d" id="revogar">Revogar</button>`
      : `<p class="sub">Nenhum autorizado. Só há um de cada vez.</p><div class="row"><input id="dn" placeholder="Nome (por exemplo, escritor)" maxlength="80" style="max-width:260px"><button class="btn p" id="autorizar">Autorizar</button></div>`}
      ${antigos.length ? `<p class="small mut" style="margin-top:12px">Revogados: ${antigos.map(d => `${esc(d.nome)} (${dt(d.revogado_em)})`).join(", ")}</p>` : ""}</div>`;
  $$("[data-rep]").forEach(b => { b.onclick = () => agir(async () => { await api(`/bridge/comandos/${b.dataset.rep}/repetir`, {method: "POST"}); sagePagina(); }, "Volta à fila"); });
  if ($("#revogar")) $("#revogar").onclick = () => { if (confirm("Revogar o escritor? Deixa de poder escrever no Sage até autorizares outro."))
    agir(async () => { await api(`/bridge/dispositivos/${ativo.id}`, {method: "DELETE"}); sagePagina(); }, "Revogado"); };
  if ($("#autorizar")) $("#autorizar").onclick = () => agir(async () => {
    const r = await api("/bridge/dispositivos", {method: "POST", body: {nome: $("#dn").value.trim()}});
    await sagePagina();
    modal(`<h2>Token do escritor</h2><p class="small">Só se vê agora. Guarda-o num ficheiro na máquina do escritor, fora do Git, e indica o caminho em SAGE_ESCRITOR_TOKEN_FILE. Quem o tiver pode falar com a app em nome do escritor.</p>
      <input id="tk" readonly value="${esc(r.token)}"><div class="row" style="margin-top:12px"><button class="btn p" id="copiar">Copiar</button><button class="btn" data-fechar>Fechar</button></div>`,
      m => { $("#copiar", m).onclick = () => navigator.clipboard.writeText($("#tk", m).value).then(() => toast("Copiado")); });
  });
}
