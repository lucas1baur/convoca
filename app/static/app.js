// Convoca — lógica do frontend
let processoAtual = null;
let EU = null;   // {username, nome, perfil} do usuário logado
const ehAdmin = ()=> !!(EU && EU.perfil === 'admin');

const $ = s => document.querySelector(s);

// --- Ícones SVG (estilo linha fina, herdam a cor do texto via currentColor) ---
// Substituem os emojis coloridos por um visual mais elegante e consistente.
const _ICONES = {
  busca: '<circle cx="11" cy="11" r="7"></circle><path d="m21 21-4.3-4.3"></path>',
  lixeira: '<path d="M3 6h18"></path><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"></path><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path>',
  copia: '<rect x="9" y="9" width="11" height="11" rx="2"></rect><path d="M5 15V5a2 2 0 0 1 2-2h10"></path>',
  documento: '<path d="M14 3v5h5"></path><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"></path><path d="M9 13h6"></path><path d="M9 17h6"></path>',
  cadeado: '<rect x="5" y="11" width="14" height="9" rx="2"></rect><path d="M8 11V7a4 4 0 0 1 8 0v4"></path>',
  alerta: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"></path><path d="M12 9v4"></path><path d="M12 17h.01"></path>',
  email: '<rect x="3" y="5" width="18" height="14" rx="2"></rect><path d="m3 7 9 6 9-6"></path>',
  check: '<path d="M20 6 9 17l-5-5"></path>',
  x: '<path d="M18 6 6 18"></path><path d="M6 6l12 12"></path>',
  desfazer: '<path d="M3 7v6h6"></path><path d="M3 13a9 9 0 1 0 3-7.7L3 8"></path>',
  lapis: '<path d="M12 20h9"></path><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"></path>',
  seta: '<path d="M5 12h14"></path><path d="m13 6 6 6-6 6"></path>',
};
function ico(nome, tam=15){
  const p = _ICONES[nome]; if (!p) return '';
  return `<svg class="ico" viewBox="0 0 24 24" width="${tam}" height="${tam}" fill="none" `
    + `stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" `
    + `aria-hidden="true">${p}</svg>`;
}

const api = async (url, opts) => {
  const r = await fetch(url, opts);
  if (r.status === 401){ location.href = '/login'; throw new Error('Não autenticado.'); }
  if (!r.ok) { const t = await r.text(); throw new Error(t || r.status); }
  return r.status === 204 ? null : r.json();
};
const form = obj => { const f = new FormData(); for (const k in obj) f.append(k, obj[k]); return f; };

// Formata a data (gravada em ISO 'AAAA-MM-DD HH:MM:SS') para o padrão brasileiro
// 'DD/MM/AAAA HH:MM', sem segundos. Se algo vier fora do esperado, devolve como veio.
function dataBR(s){
  if (!s) return '';
  const m = String(s).match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
  if (!m) return s;
  const [, ano, mes, dia, hh, mm] = m;
  return `${dia}/${mes}/${ano} ${hh}:${mm}`;
}

// Sufixo " · por fulano" para o log; legados (autor nulo) viram 'autor não informado'.
function autorTag(autor){
  return autor ? ` · por ${autor}` : ' · autor não informado';
}

// Status da verificação (hetero/documental) na ficha. Distingue os três estados:
// não convocado · convocado aguardando resultado · resultado já lançado.
// Antes mostrava só o resultado, e um convocado ainda sem resultado aparecia
// como 'não convocado', contradizendo o histórico.
// Monta a linha de estimativa de chance na ficha (uso interno da comissão).
// Não é promessa: é uma leitura da fila real + vagas, com faixa qualitativa.
function linhaChance(ch){
  if (!ch) return '';
  const cor = {
    'Iminente':'t-ok', 'Boa':'t-ok', 'Média':'t-espera', 'Remota':'t-erro',
    'Matriculado':'t-ok', 'Convocado':'t-ok', 'Fora da disputa':'t-erro',
  }[ch.faixa] || 't-neutro';
  return `<div class="ficha-linha">`
    + `<span title="Perspectiva de convocação estimada pela posição na fila e pelas vagas. Uso interno; não é promessa ao candidato.">Chance de convocação</span>`
    + `<span><span class="tarja ${cor}">${ch.faixa}</span>`
    + (ch.detalhe ? `<div class="num" style="font-size:.76rem;color:var(--tinta-suave);margin-top:4px">${ch.detalhe}</div>` : '')
    + `</span></div>`;
}

// Linha do termo de desistência na ficha. Mostra o link (se houver) e permite
// anexar/editar. Só aparece para quem tem uma convocação de desistência (convId).
function linhaTermoFicha(c, convId){
  if (!convId) return '';  // não há desistência registrada: nada a mostrar
  const id = c.id;
  if (c.termo_link){
    return `<div class="ficha-linha"><span>Termo de desistência</span><span>`
      + `<a href="${c.termo_link}" target="_blank" class="btn-termo">Abrir termo</a> `
      + `<button class="btn-mini" title="Editar o link do termo" onclick="editarTermo(${convId}, ${JSON.stringify(c.termo_link)}, ${id})">${ico('lapis')}</button>`
      + `</span></div>`;
  }
  return `<div class="ficha-linha"><span>Termo de desistência</span><span>`
    + `<button class="btn-termo-pendente btn-ico" title="Anexar o termo (chegou depois)" onclick="editarTermo(${convId}, null, ${id})">${ico('alerta',14)} anexar termo</button>`
    + `</span></div>`;
}

function statusHetero(c){
  if (c.resultado_hetero) return tarjaHetero(c.resultado_hetero);
  if (c.convocado_hetero) return '<span class="tarja t-espera">Convocado (aguardando resultado)</span>';
  return '<span class="tarja t-neutro">Não convocado</span>';
}

function toast(msg, erro=false){
  const t = $('#toast'); t.textContent = msg; t.className = 'toast' + (erro?' erro':'');
  setTimeout(()=>t.classList.add('hidden'), 3200);
}
function modal(html, largo=false){
  $('#modalBody').innerHTML = html;
  const box = document.querySelector('#modal .modal-box');
  if (box) box.classList.toggle('modal-box--largo', !!largo);
  $('#modal').classList.remove('hidden');
}
function fecharModal(){ $('#modal').classList.add('hidden'); }
// fecha o modal ao clicar no fundo escuro (fora da caixa) ou apertar Esc
$('#modal').addEventListener('click', e=>{ if (e.target.id === 'modal') fecharModal(); });
document.addEventListener('keydown', e=>{ if (e.key === 'Escape') fecharModal(); });

// ---- Tabs ----
document.querySelectorAll('.tabs button').forEach(b=>{
  b.onclick = ()=>{
    document.querySelectorAll('.tabs button').forEach(x=>x.classList.remove('active'));
    document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
    b.classList.add('active');
    $('#'+b.dataset.tab).classList.add('active');
    carregarTab(b.dataset.tab);
  };
});

// ---- Processos ----
async function carregarProcessos(){
  const ps = await api('/api/processos');
  const sel = $('#processoSel');
  sel.innerHTML = ps.map(p=>`<option value="${p.id}">${p.nome}</option>`).join('');
  if (ps.length){ processoAtual = ps[0].id; sel.value = processoAtual; }
  else { processoAtual = null; }
  carregarTab('painel');
}
$('#processoSel').onchange = e => { processoAtual = +e.target.value; carregarTab(tabAtiva()); };
$('#btnConsultar').onclick = ()=> abrirConsulta();
$('#novoProc').onclick = async ()=>{
  const nome = prompt('Nome do processo seletivo (ex.: PS 1048/2025 — Enfermagem):');
  if (!nome) return;
  const p = await api('/api/processos', {method:'POST', body:form({nome})});
  await carregarProcessos();
  $('#processoSel').value = p.id; processoAtual = p.id; carregarTab('painel');
  toast('Processo criado.');
};
$('#excluirProc').onclick = async ()=>{
  if (!processoAtual){ toast('Nenhum processo selecionado.', true); return; }
  const sel = $('#processoSel');
  const nome = sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].text : 'este processo';
  if (!confirm(`Excluir “${nome}”? Isso apaga em definitivo todos os candidatos, `
    + 'vagas, chamadas e o histórico deste processo. Esta ação não pode ser desfeita.')) return;
  try{
    const r = await api(`/api/processos/${processoAtual}/excluir`, {method:'POST'});
    toast(`Processo “${r.nome}” excluído.`);
    await carregarProcessos();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

const tabAtiva = ()=> document.querySelector('.tabs button.active').dataset.tab;

function carregarTab(tab){
  // 'regras' e 'admin' não dependem de um processo selecionado.
  if (!processoAtual && tab!=='regras' && tab!=='admin'){ return; }
  ({painel:carregarPainel, hetero:carregarHetero, chamadas:carregarChamadas,
    vagas:carregarVagas, log:carregarLog, regras:carregarRegras,
    admin:carregarAdmin}[tab] || (()=>{}))();
}

// Gera uma cor estável a partir do nome do curso (mesma cor sempre para o mesmo
// curso). Usa HSL com matiz derivada de um hash simples do texto; saturação e
// luminosidade fixas garantem cores legíveis e distintas.
function corCurso(nome){
  if (!nome) return {fundo:'#eee', borda:'#ccc', texto:'#555'};
  let h = 0;
  for (let i=0;i<nome.length;i++){ h = (h*31 + nome.charCodeAt(i)) % 360; }
  return {
    borda: `hsl(${h} 55% 45%)`,
    fundo: `hsl(${h} 55% 95%)`,
    texto: `hsl(${h} 55% 30%)`,
  };
}

// Chip colorido com o nome do curso, para usar nas tabelas (cor estável por curso).
function chipCurso(nome){
  if (!nome) return '—';
  const cor = corCurso(nome);
  return `<span class="chip-curso" style="background:${cor.fundo};color:${cor.texto};border:1px solid ${cor.borda}">${nome}</span>`;
}

// Abrevia o nome do curso para caber em tabelas apertadas: usa as iniciais das
// palavras significativas (ignora conectores). O nome completo vai no title (hover).
function abreviarCurso(nome){
  if (!nome) return '—';
  const ignora = new Set(['de','da','do','das','dos','e','em','-','–']);
  const palavras = nome.split(/\s+/).filter(p=>p && !ignora.has(p.toLowerCase()));
  // pega as iniciais das palavras significativas (máx 4 letras)
  const sigla = palavras.map(p=>p[0]).join('').toUpperCase().slice(0,4);
  return sigla || nome.slice(0,4).toUpperCase();
}

// Chip compacto: sigla visível, nome completo no hover. Para tabelas apertadas.
function chipCursoCompacto(nome){
  if (!nome) return '—';
  const cor = corCurso(nome);
  return `<span class="chip-curso" title="${nome}" style="background:${cor.fundo};color:${cor.texto};border:1px solid ${cor.borda}">${abreviarCurso(nome)}</span>`;
}

// ---- Painel / import ----
async function carregarPainel(){
  const cursos = await api(`/api/processos/${processoAtual}/cursos`);
  $('#cursosLista').innerHTML = cursos.length ? cursos.map(c=>{
    const cor = corCurso(c.nome);
    const podeExcluir = !c.tem_chamada;
    const btnExcluir = podeExcluir
      ? `<button class="btn-excluir-curso so-admin" onclick="event.stopPropagation(); excluirCurso(${c.id}, '${c.nome.replace(/'/g,"\\'")}')">Excluir curso</button>`
      : `<span class="num" title="Já tem chamada de matrícula gerada">bloqueado (tem chamada)</span>`;
    const tipoTxt = c.tipo
      ? `<span class="tarja t-neutro">${c.tipo}</span>`
      : `<span class="num" title="Tipo não definido">tipo não definido</span>`;
    return `
    <div class="curso-card curso-card-clicavel" style="border-left:5px solid ${cor.borda};background:${cor.fundo}"
         title="Ver todos os candidatos deste curso" onclick="verCandidatosCurso(${c.id})">
      <h3 style="color:${cor.texto}">${c.nome}</h3>
      <div class="nums">
        <span><b>${c.candidatos}</b>candidatos</span>
        <span><b>${c.vagas}</b>vagas</span>
      </div>
      <div class="curso-tipo-linha" onclick="event.stopPropagation()">Tipo: ${tipoTxt}
        <button class="btn-mini" title="Definir o tipo do curso (Integrado/Subsequente/Superior)" onclick="event.stopPropagation(); editarTipoCurso(${c.id}, ${JSON.stringify(c.tipo||'')})">${ico('lapis',13)} editar</button>
      </div>
      <div class="curso-acoes">${btnExcluir}</div>
    </div>`;
  }).join('') : '<p class="vazio">Nenhum curso importado ainda.</p>';
}

// Rótulos curtos e amigáveis para as situações internas.
function rotuloSituacao(s){
  const m = {
    MATRICULADO:'Matriculado', CONVOCADO:'Convocado', AGUARDANDO:'Aguardando',
    SO_AC:'Só ampla concorrência', ELIMINADO:'Eliminado', DESISTENTE:'Desistente',
    PERDEU_VAGA:'Perdeu a vaga', INDEFERIDO:'Indeferido',
    DESISTIU_APOS_INICIO:'Desistiu após início',
  };
  return m[(s||'').toUpperCase()] || s || '—';
}
function corSituacao(s){
  const u = (s||'').toUpperCase();
  if (u==='MATRICULADO') return 't-ok';
  if (u==='CONVOCADO') return 't-carimbo';
  if (u==='AGUARDANDO' || u==='SO_AC') return 't-espera';
  if (['ELIMINADO','DESISTENTE','PERDEU_VAGA','INDEFERIDO','DESISTIU_APOS_INICIO'].includes(u)) return 't-erro';
  return 't-neutro';
}

// Abre um retrato de TODOS os candidatos do curso, com situação e chance atual.
window.verCandidatosCurso = async (cursoId)=>{
  modal('<p class="hint">Carregando candidatos…</p>', true);
  let d;
  try { d = await api(`/api/curso/${cursoId}/candidatos`); }
  catch(e){ modal('<p class="vazio">Não foi possível carregar a lista.</p>', true); return; }
  const corChance = (f)=>({
    'Iminente':'t-ok','Boa':'t-ok','Média':'t-espera','Remota':'t-erro'
  }[f] || '');
  // resumo no topo: contagem por situação (ordenada do mais relevante)
  const cont = {};
  d.candidatos.forEach(c=>{ const k=(c.situacao_atual||'—').toUpperCase(); cont[k]=(cont[k]||0)+1; });
  const ordem = ['MATRICULADO','CONVOCADO','AGUARDANDO','SO_AC','PERDEU_VAGA','DESISTIU_APOS_INICIO','DESISTENTE','ELIMINADO','INDEFERIDO'];
  const chaves = Object.keys(cont).sort((a,b)=>{
    const ia=ordem.indexOf(a), ib=ordem.indexOf(b);
    return (ia<0?99:ia)-(ib<0?99:ib);
  });
  const resumo = chaves.map(k=>
    `<span class="resumo-chip"><span class="tarja ${corSituacao(k)}">${rotuloSituacao(k)}</span><b>${cont[k]}</b></span>`
  ).join('');

  const linhas = d.candidatos.map(c=>{
    const chance = (c.chance_faixa && !['Matriculado','Convocado','Fora da disputa'].includes(c.chance_faixa))
      ? `<span class="tarja ${corChance(c.chance_faixa)}" title="${(c.chance_detalhe||'').replace(/"/g,'&quot;')}">${c.chance_faixa}</span>`
      : '<span class="celula-vazia">—</span>';
    const mod = c.modalidade_classificacao || c.modalidade_inscricao || '—';
    return `<tr onclick="ficha(${c.id})">
      <td class="num col-pos">${c.posicao_geral ?? '—'}</td>
      <td class="col-nome">${c.nome}</td>
      <td class="num">${c.inscricao||'—'}</td>
      <td><span class="tarja t-neutro">${mod}</span></td>
      <td><span class="tarja ${corSituacao(c.situacao_atual)}">${rotuloSituacao(c.situacao_atual)}</span></td>
      <td>${chance}</td></tr>`;
  }).join('');

  modal(`
    <h2>${d.curso}</h2>
    <p class="hint" style="margin:2px 0 12px">${d.total} candidato(s) — retrato atual após a última chamada. Clique numa linha para abrir a ficha.</p>
    <div class="resumo-situacoes">${resumo}</div>
    <div class="lista-cand">
      <table class="grid grid-cand">
        <thead><tr>
          <th class="col-pos">Pos.</th><th>Candidato</th><th>Inscrição</th>
          <th>Modalidade</th><th>Situação</th><th>Chance</th>
        </tr></thead>
        <tbody>${linhas}</tbody>
      </table>
    </div>`, true);
};

// Define o tipo do curso (Integrado/Subsequente/Superior). É só um rótulo para
// exibição e exportação ao sistema de formulários: não mexe em vagas nem no motor.
window.editarTipoCurso = (id, atual)=>{
  const opcoes = ['Integrado','Subsequente','Superior'];
  const radios = opcoes.map(o=>
    `<label class="opt-tipo"><input type="radio" name="tipoCurso" value="${o}" ${atual===o?'checked':''}> ${o}</label>`
  ).join('');
  modal(`
    <h2>Tipo do curso</h2>
    <p class="hint">Define o tipo para exibição e exportação ao sistema de formulários. Não altera vagas nem a geração de chamadas.</p>
    <div class="tipos-curso">${radios}
      <label class="opt-tipo"><input type="radio" name="tipoCurso" value="" ${!atual?'checked':''}> (sem tipo definido)</label>
    </div>
    <div class="form-acoes" style="margin-top:16px">
      <button class="btn-primary" onclick="salvarTipoCurso(${id})">Salvar</button>
      <button class="btn-ghost" onclick="fecharModal()">Cancelar</button>
    </div>`);
};

window.salvarTipoCurso = async (id)=>{
  const sel = document.querySelector('input[name="tipoCurso"]:checked');
  const tipo = sel ? sel.value : '';
  try{
    await api(`/api/curso/${id}/tipo`, {method:'POST', body:form({tipo})});
    toast(tipo ? `Tipo definido: ${tipo}.` : 'Tipo removido.');
    fecharModal();
    carregarPainel();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

window.excluirCurso = async (id, nome)=>{
  if (!confirm(`Excluir o curso “${nome}”? Isso apaga todos os candidatos e vagas `
    + 'deste curso (e a heteroidentificação deles, se houver). Esta ação não pode ser '
    + 'desfeita. Só é permitido enquanto o curso não tem chamada de matrícula.')) return;
  try{
    const r = await api(`/api/curso/${id}/excluir`, {method:'POST'});
    toast(`Curso “${r.nome}” excluído.`);
    carregarPainel();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

$('#btnImportar').onclick = async ()=>{
  const f = $('#arquivo').files[0];
  if (!f){ toast('Selecione um arquivo .xlsx', true); return; }
  if (!processoAtual){ toast('Crie um processo primeiro.', true); return; }
  const fd = new FormData();
  fd.append('arquivo', f);
  if ($('#cursoNome').value) fd.append('curso_nome', $('#cursoNome').value);
  $('#btnImportar').disabled = true; $('#btnImportar').textContent = 'Importando…';
  try{
    const r = await api(`/api/processos/${processoAtual}/importar`, {method:'POST', body:fd});
    const blocos = r.cursos.map(cu=>{
      const vagasHtml = Object.entries(cu.vagas).map(([m,n])=>`<span class="tarja t-carimbo">${m}: ${n}</span>`).join(' ');
      return `<div style="margin-bottom:12px">
        <h3 style="margin:0 0 4px">${cu.curso}</h3>
        <p style="margin:0">${cu.candidatos} candidatos (${cu.classificados} classificados, ${cu.lista_espera} em lista de espera).</p>
        <p style="margin:4px 0 0"><b>Vagas:</b> ${vagasHtml || '—'}</p>
      </div>`;
    }).join('');
    const plural = r.cursos.length > 1 ? `${r.cursos.length} cursos` : '1 curso';
    $('#importResumo').innerHTML = `
      <div class="panel" style="margin-top:16px;background:var(--verde-fundo);border-color:#bcdccb">
        <h2>Importado: ${plural}, ${r.importados} candidatos no total</h2>
        ${r.contatos_atualizados ? `<p class="btn-ico" style="margin:0 0 8px">${ico('email',15)}<span><b>${r.contatos_atualizados}</b> candidato(s) já existente(s) tiveram o contato (e-mail/telefone) atualizado.</span></p>` : ''}
        ${blocos}
        <p><b>Próximo passo:</b> vá em <b>Heteroidentificação</b>, convoque os PPI/Q e lance os
           resultados. Só depois, na aba <b>Chamadas</b>, gere a 1ª chamada de cada curso.</p>
      </div>`;
    toast(`Planilha importada: ${plural}.`);
    carregarPainel();
  }catch(e){ toast('Erro ao importar: '+e.message, true); }
  finally{ $('#btnImportar').disabled = false; $('#btnImportar').textContent = 'Importar planilha'; }
};

// ---- Heteroidentificação ----
let heteroDados = [];        // dados carregados da API (ordem original = posição)
let heteroOrdenacao = 'posicao'; // 'posicao' | 'nome'

async function carregarHetero(){
  const [dados, status] = await Promise.all([
    api(`/api/processos/${processoAtual}/hetero`),
    api(`/api/processos/${processoAtual}/hetero/status`)
  ]);
  heteroDados = dados;
  // popular o filtro de curso (preservando a seleção)
  const cursos = [...new Set(dados.map(r=>r.curso_nome))].filter(Boolean).sort();
  const sel = $('#heteroCursoFiltro');
  const atual = sel.value;
  sel.innerHTML = '<option value="">Todos os cursos</option>' +
    cursos.map(c=>`<option value="${c}">${c}</option>`).join('');
  sel.value = atual;
  renderHeteroAcao(status);
  renderHeteroResumo();
  renderHetero();
}

// Resumo de quantos candidatos foram convocados para verificação: total geral
// (PPI + Q) e a quebra por curso. Usa os dados já carregados em heteroDados.
function renderHeteroResumo(){
  const el = $('#heteroResumo');
  if (!el) return;
  if (!heteroDados.length){ el.innerHTML = ''; return; }

  const totalPPI = heteroDados.filter(r=>r.tipo_verificacao==='PPI').length;
  const totalQ   = heteroDados.filter(r=>r.tipo_verificacao==='Q').length;
  const totalGeral = totalPPI + totalQ;

  // agrupa por curso: {curso: {ppi, q}}
  const porCurso = {};
  heteroDados.forEach(r=>{
    const c = r.curso_nome || '—';
    if (!porCurso[c]) porCurso[c] = {ppi:0, q:0};
    if (r.tipo_verificacao==='PPI') porCurso[c].ppi++;
    else if (r.tipo_verificacao==='Q') porCurso[c].q++;
  });

  const cards = Object.keys(porCurso).sort().map(nome=>{
    const cor = corCurso(nome);
    const d = porCurso[nome];
    const total = d.ppi + d.q;
    return `<div class="resumo-card" style="border-left:4px solid ${cor.borda}">
      <div class="resumo-card-nome" style="color:${cor.texto}" title="${nome}">${nome}</div>
      <div class="resumo-card-num">${total}</div>
      <div class="resumo-card-det">PPI: ${d.ppi} &middot; Q: ${d.q}</div>
    </div>`;
  }).join('');

  el.innerHTML = `
    <div class="resumo-geral">
      <span class="resumo-geral-total"><b>${totalGeral}</b> convocados para verificação</span>
      <span class="resumo-geral-sep">|</span>
      <span><b>${totalPPI}</b> heteroidentificação (PPI)</span>
      <span class="resumo-geral-sep">|</span>
      <span><b>${totalQ}</b> análise documental (Q)</span>
    </div>
    <div class="resumo-cards">${cards}</div>`;
}

function renderHeteroAcao(status){
  const acao = $('#heteroAcao');
  if (!status.convocada){
    acao.innerHTML = `<button class="btn-primary" onclick="convocarHetero()">Convocar para verificação (PPI + Q)</button>`;
  } else if (status.pode_refazer){
    acao.innerHTML = `<button class="btn-excluir so-admin btn-ico" onclick="refazerHetero()">${ico('desfazer',14)} Refazer convocação</button>`;
  } else {
    acao.innerHTML = `<span class="num" title="A 1ª chamada já foi gerada">verificação concluída</span>`;
  }
}

window.convocarHetero = async ()=>{
  try{
    const r = await api(`/api/processos/${processoAtual}/hetero/convocar`, {method:'POST'});
    const nppi = r.convocados_ppi ? r.convocados_ppi.length : 0;
    const nq = r.convocados_q ? r.convocados_q.length : 0;
    toast(`Convocados: ${nppi} para heteroidentificação (PPI) e ${nq} para análise documental (Q).`);
    carregarHetero();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

window.refazerHetero = async ()=>{
  if (!confirm('Refazer a heteroidentificação? A convocação atual e todos os '
    + 'resultados lançados (homologado/indeferido/ausente) serão apagados, e você '
    + 'convoca de novo do zero. Só é possível enquanto a 1ª chamada não foi gerada.')) return;
  try{
    await api(`/api/processos/${processoAtual}/hetero/excluir`, {method:'POST'});
    toast('Heteroidentificação desfeita. Convoque novamente.'); carregarHetero();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

function renderHetero(){
  // separa os dados pelos dois tipos de verificação e preenche cada tabela
  renderHeteroGrupo('PPI', '#heteroTabelaPPI');
  renderHeteroGrupo('Q', '#heteroTabelaQ');
}

function renderHeteroGrupo(tipo, seletorTabela){
  const t = $(seletorTabela);
  const vazioMsg = tipo === 'PPI'
    ? 'Ninguém convocado para heteroidentificação.'
    : 'Ninguém convocado para análise documental.';
  // localiza o container de ação em massa deste grupo (criado logo abaixo)
  const acaoId = tipo === 'PPI' ? '#heteroMassaPPI' : '#heteroMassaQ';
  const acaoEl = $(acaoId);
  if (!heteroDados.length){
    t.innerHTML = `<tr><td class="vazio">${vazioMsg}</td></tr>`;
    if (acaoEl) acaoEl.innerHTML = '';
    return;
  }

  // filtra por tipo de verificação, por curso, e aplica a ordenação
  const filtroCurso = $('#heteroCursoFiltro').value;
  let rows = heteroDados.filter(r => r.tipo_verificacao === tipo);
  if (filtroCurso) rows = rows.filter(r=>r.curso_nome === filtroCurso);
  if (heteroOrdenacao === 'nome'){
    rows = rows.slice().sort((a,b)=> (a.nome||'').localeCompare(b.nome||'', 'pt', {sensitivity:'base'}));
  }
  if (!rows.length){
    t.innerHTML = `<tr><td class="vazio">${vazioMsg}</td></tr>`;
    if (acaoEl) acaoEl.innerHTML = '';
    return;
  }

  // botão "homologar todos os pendentes" (só aparece se houver pendentes na visão atual)
  const pendentes = rows.filter(r => !r.resultado_hetero);
  if (acaoEl){
    acaoEl.innerHTML = pendentes.length
      ? `<button class="btn-ghost" onclick="homologarTodos('${tipo}')">✓ Homologar todos os pendentes (${pendentes.length})</button>`
      : `<span class="num">Todos já têm resultado.</span>`;
  }

  const seta = heteroOrdenacao === 'nome' ? ' ▲' : '';
  const dica = heteroOrdenacao === 'nome' ? 'Ordenado por nome (clique para voltar à ordem de posição)'
                                          : 'Clique para ordenar por nome';
  // cabeçalho: PPI mostra coluna PPI; Q mostra coluna Q
  const colPos = tipo === 'PPI' ? 'PPI' : 'Q';
  const posFn = tipo === 'PPI' ? posPPI : posQ;

  t.innerHTML = `<tr>
      <th class="th-clicavel" onclick="alternarOrdemHetero()" title="${dica}">Candidato${seta}</th>
      <th>Curso</th><th>Situação</th><th>Inscrição</th><th>${colPos}</th><th>Resultado</th><th>Ação</th></tr>` +
    rows.map(r=>{
      // travado: candidato já tem resultado E o curso dele já tem chamada de matrícula
      const travado = r.resultado_hetero && r.curso_tem_chamada;
      const acoes = travado
        ? `<span class="travado-aviso" title="O curso já tem chamada gerada; a verificação não pode mais ser alterada">${ico('cadeado')}</span>`
        : `<div class="acoes-result acoes-compactas">
            <button class="btn-mini btn-ok" title="Homologar / deferir" onclick="resHetero(${r.candidato_id},'HOMOLOGADO')">${ico('check',16)}</button>
            <button class="btn-mini btn-no" title="Indeferir" onclick="resHetero(${r.candidato_id},'INDEFERIDO')">${ico('x',16)}</button>
            <button class="btn-mini btn-neutro" title="Ausente" onclick="resHetero(${r.candidato_id},'AUSENTE')">A</button>
          </div>`;
      return `<tr>
        <td><span class="nome-link" onclick="ficha(${r.candidato_id})">${r.nome}</span></td>
        <td>${chipCursoCompacto(r.curso_nome)}</td>
        <td>${tarjaSituacao(r.situacao_banca)}</td>
        <td class="num">${r.inscricao}</td>
        <td class="num">${posFn(r)}</td>
        <td>${tarjaHetero(r.resultado_hetero)}</td>
        <td>${acoes}</td></tr>`;
    }).join('');
}

window.alternarOrdemHetero = ()=>{
  heteroOrdenacao = (heteroOrdenacao === 'nome') ? 'posicao' : 'nome';
  renderHetero();
};
$('#heteroCursoFiltro').onchange = renderHetero;

function tarjaHetero(r){
  if (!r) return '<span class="tarja t-neutro">Pendente</span>';
  if (r==='HOMOLOGADO') return '<span class="tarja t-ok">Homologado</span>';
  return `<span class="tarja t-erro">${r[0]+r.slice(1).toLowerCase()}</span>`;
}
function tarjaSituacao(s){
  const up = (s||'').toUpperCase();
  if (up === 'CLASSIFICADO') return '<span class="tarja t-ok">Classificado</span>';
  if (up.includes('ESPERA')) return '<span class="tarja t-espera">Lista de espera</span>';
  return `<span class="tarja t-neutro">${s || '—'}</span>`;
}
// Posição PPI (LB_PPI / LI_PPI) numa coluna compacta.
function posPPI(r){
  const partes = [];
  if (r.pos_lb_ppi != null) partes.push(`LB:${r.pos_lb_ppi}`);
  if (r.pos_li_ppi != null) partes.push(`LI:${r.pos_li_ppi}`);
  return partes.length ? partes.join(' ') : '—';
}
// Posição Q (LB_Q / LI_Q) numa coluna compacta.
function posQ(r){
  const partes = [];
  if (r.pos_lb_q != null) partes.push(`LB:${r.pos_lb_q}`);
  if (r.pos_li_q != null) partes.push(`LI:${r.pos_li_q}`);
  return partes.length ? partes.join(' ') : '—';
}
window.resHetero = async (id, res)=>{
  await api(`/api/hetero/${id}/resultado`, {method:'POST', body:form({resultado:res})});
  toast(`Registrado: ${res.toLowerCase()}.`); carregarHetero();
};

// Homologa em massa os PENDENTES da visão atual (por tipo PPI/Q e filtro de curso).
// Não mexe em quem já tem resultado. Pede confirmação mostrando a quantidade.
window.homologarTodos = async (tipo)=>{
  const filtroCurso = $('#heteroCursoFiltro').value;
  let alvo = heteroDados.filter(r => r.tipo_verificacao === tipo && !r.resultado_hetero);
  if (filtroCurso) alvo = alvo.filter(r => r.curso_nome === filtroCurso);
  if (!alvo.length){ toast('Não há pendentes para homologar.', true); return; }

  const nomeGrupo = tipo === 'PPI' ? 'heteroidentificação' : 'análise documental';
  const escopo = filtroCurso ? ` do curso “${filtroCurso}”` : '';
  if (!confirm(`Homologar todos os ${alvo.length} candidatos pendentes da ${nomeGrupo}${escopo}? `
    + 'Isso registra o resultado HOMOLOGADO para cada um. Quem já tem resultado não é alterado. '
    + 'Você pode corrigir individualmente depois, se precisar.')) return;

  let ok = 0, erros = 0;
  for (const r of alvo){
    try{
      await api(`/api/hetero/${r.candidato_id}/resultado`, {method:'POST', body:form({resultado:'HOMOLOGADO'})});
      ok++;
    }catch(_){ erros++; }
  }
  toast(erros ? `${ok} homologados, ${erros} com erro.` : `${ok} candidatos homologados.`, erros>0);
  carregarHetero();
};

// ---- Chamadas (por curso) ----
let chamadasDados = null;   // {chs, cursos} carregados do servidor

async function carregarChamadas(){
  const [chs, cursos] = await Promise.all([
    api(`/api/processos/${processoAtual}/chamadas`),
    api(`/api/processos/${processoAtual}/cursos`)
  ]);
  chamadasDados = {chs, cursos};

  // popular o filtro de curso (preservando a seleção)
  const sel = $('#chamadasCursoFiltro');
  const atual = sel.value;
  sel.innerHTML = '<option value="">Todos os cursos</option>' +
    cursos.slice().sort((a,b)=>a.nome.localeCompare(b.nome))
      .map(c=>`<option value="${c.nome}">${c.nome}</option>`).join('');
  sel.value = atual;

  renderChamadas();
}

// Copia os contatos dos convocados de uma chamada para a área de transferência,
// em formato tabular (cola direto no Excel/Sheets ou numa mensagem). Exclui os
// DESISTENTES (não são convocações reais). Ajuda no contato da chamada.
// Mascara um CPF para publicação (padrão LGPD de editais): esconde os 3 primeiros
// e os 2 últimos dígitos, mantendo o miolo. Ex.: 120.150.626-37 -> ***.150.626-**
// Funciona com o CPF já pontuado ou só dígitos. Se não houver 11 dígitos, devolve
// o que for possível mascarado de forma conservadora.
function mascararCpf(cpf){
  const d = String(cpf||'').replace(/\D/g,'');
  if (d.length !== 11) return cpf ? '***' : '';
  return `***.${d.slice(3,6)}.${d.slice(6,9)}-**`;
}

// Formata um CPF no padrão ###.###.###-## com TODOS os dígitos visíveis (sem
// máscara). Usado na exportação para o sistema de formulários.
// CPFs com menos de 11 dígitos são preenchidos com ZERO À ESQUERDA até 11 (caso
// comum de CPF que perdeu o zero inicial ao ser importado como número:
// 7432109648 -> 07432109648 -> 074.321.096-48). Com mais de 11 dígitos ou vazio,
// devolve o que veio sem alterar (não há como adivinhar com segurança).
function cpfFormatado(cpf){
  let d = String(cpf||'').replace(/\D/g,'');
  if (!d) return '';
  if (d.length < 11) d = d.padStart(11, '0');
  if (d.length !== 11) return cpf || '';
  return `${d.slice(0,3)}.${d.slice(3,6)}.${d.slice(6,9)}-${d.slice(9)}`;
}

// Normaliza um nome em CAIXA ALTA para "Primeira Maiúscula", mantendo preposições
// comuns em minúsculo (de, da, do, das, dos, e). Ex.: 'THAIS LOPES DOS SANTOS'
// -> 'Thais Lopes dos Santos'.
function nomeNormal(nome){
  const minusc = new Set(['de','da','do','das','dos','e','di','du','em','no','na','a','o']);
  return String(nome||'').toLowerCase().split(/\s+/).filter(Boolean).map((p,i)=>{
    if (i>0 && minusc.has(p)) return p;
    return p.charAt(0).toUpperCase() + p.slice(1);
  }).join(' ');
}

// Monta a mensagem padrão de convocação (WhatsApp/e-mail) para um convocado.
function mensagemConvocacao(cv, numeroChamada){
  const nome = nomeNormal(cv.nome);
  const curso = cv.curso_nome ? nomeNormal(cv.curso_nome) : 'seu curso';
  const mod = cv.modalidade_convocacao || '';
  const modTxt = mod ? `, modalidade ${mod}` : '';
  return `Prezado(a) ${nome}, você foi convocado(a) para a matrícula na ${numeroChamada}ª chamada `
    + `do processo seletivo do IFNMG – Campus Teófilo Otoni, no curso ${curso}${modTxt}. `
    + `Consulte o edital e os procedimentos em www.ifnmg.edu.br/teofilootoni. `
    + `Atenciosamente, Comissão de Matrícula.`;
}

// Motivo da convocação para o edital (técnico e curto), para dar transparência:
// explica por que o candidato foi chamado naquela vaga. Usa o motivo do log
// (fonte auditável) para detectar se foi classificação direta ou remanejamento;
// monta a frase curta com as siglas de inscrição e de convocação.
//   classificado direto:  'AC (classificação direta)'
//   remanejado:           'LB_PPI → AC (remanejamento)'
//   lista de espera:      'AC (lista de espera)'
function motivoEdital(cv){
  const ins = cv.modalidade_inscricao || '';
  const conv = cv.modalidade_convocacao || '';
  const motivo = (cv.motivo_convocacao || '').toLowerCase();
  let tipo = '';
  if (motivo.includes('remanej')) tipo = 'remanejamento';
  else if (motivo.includes('interesse') || motivo.includes('não respondeu') || motivo.includes('espera')) tipo = 'lista de espera';
  else if (motivo.includes('classificado pela banca')) tipo = 'classificação direta';
  // monta o texto
  if (tipo === 'remanejamento' && ins && conv && ins !== conv)
    return `${ins} → ${conv} (remanejamento)`;
  if (tipo) return `${conv}${tipo === 'classificação direta' ? '' : ''} (${tipo})`;
  // sem log: cai nas modalidades
  if (ins && conv && ins !== conv) return `${ins} → ${conv} (remanejamento)`;
  return conv ? `${conv} (classificação)` : '—';
}

// Rótulo legível do resultado da matrícula/chamada (ou 'Pendente' se ainda não lançado).
function rotuloResultado(res){
  const m = {
    HOMOLOGADO:'Homologado', INDEFERIDO:'Indeferido',
    NAO_COMPARECEU:'Não compareceu', NAO_REALIZOU:'Não realizou',
    DESISTENTE:'Desistente',
  };
  return res ? (m[res] || res) : 'Pendente';
}

// Copia um texto tabular (TSV) para a área de transferência, com fallback em modal.
async function copiarTabela(texto, titulo, okMsg){
  try {
    await navigator.clipboard.writeText(texto);
    toast(okMsg);
  } catch(e){
    modal(`<h2>${titulo}</h2>
      <p class="hint">Não consegui copiar automaticamente. Selecione o texto abaixo e copie (Ctrl+C):</p>
      <textarea style="width:100%;height:240px;font-family:monospace;font-size:.8rem">${texto.replace(/</g,'&lt;')}</textarea>`);
  }
}

window.copiarContatos = async (chamadaId)=>{
  if (!chamadasDados) return;
  const ch = chamadasDados.chs.find(c=>c.id===chamadaId);
  if (!ch){ toast('Chamada não encontrada.', true); return; }
  const convs = ch.convocacoes.filter(cv=>cv.candidato_id && cv.resultado!=='DESISTENTE');
  if (!convs.length){ toast('Nenhum convocado para copiar.', true); return; }
  const cab = ['Nome','Curso','Modalidade','E-mail','Telefone','Mensagem'];
  const linhas = convs.map(cv=>[
    cv.nome||'', cv.curso_nome||'',
    cv.modalidade_convocacao||'', cv.email||'', cv.telefone||'',
    mensagemConvocacao(cv, ch.numero)
  ].join('\t'));
  const texto = [cab.join('\t'), ...linhas].join('\n');
  const semContato = convs.filter(cv=>!cv.email && !cv.telefone).length;
  let msg = `${convs.length} contato(s) copiado(s). Cole no Excel, Sheets ou numa mensagem.`;
  if (semContato) msg += ` (${semContato} sem e-mail/telefone cadastrado)`;
  copiarTabela(texto, `Contatos da ${ch.numero}ª chamada`, msg);
};

// Copia os dados formatados para publicação no edital: Nome, CPF mascarado, Curso,
// Modalidade da chamada e Resultado. Inclui todos os convocados (menos desistentes).
window.copiarDadosEdital = async (chamadaId)=>{
  if (!chamadasDados) return;
  const ch = chamadasDados.chs.find(c=>c.id===chamadaId);
  if (!ch){ toast('Chamada não encontrada.', true); return; }
  const convs = ch.convocacoes.filter(cv=>cv.candidato_id && cv.resultado!=='DESISTENTE');
  if (!convs.length){ toast('Nenhum convocado para copiar.', true); return; }
  const cab = ['Nº','Nome','CPF','Curso','Modalidade','Motivo da convocação','Resultado'];
  const linhas = convs.map((cv,i)=>[
    i+1, cv.nome||'', mascararCpf(cv.cpf), cv.curso_nome||'',
    cv.modalidade_convocacao||'', motivoEdital(cv), rotuloResultado(cv.resultado)
  ].join('\t'));
  const texto = [cab.join('\t'), ...linhas].join('\n');
  copiarTabela(texto, `Dados para o edital — ${ch.numero}ª chamada`,
    `${convs.length} registro(s) copiado(s) com CPF mascarado. Cole na tabela do edital.`);
};

// Copia os dados dos convocados para o SISTEMA DE FORMULÁRIOS (TSV), com CPF
// COMPLETO (sem máscara). Colunas: CPF, Nome, Tipo (do curso), Curso, Modalidade
// da convocação, Chamada (número). Exclui desistentes. Cola direto em planilha.
window.copiarFormularios = async (chamadaId)=>{
  if (!chamadasDados) return;
  const ch = chamadasDados.chs.find(c=>c.id===chamadaId);
  if (!ch){ toast('Chamada não encontrada.', true); return; }
  const convs = ch.convocacoes.filter(cv=>cv.candidato_id && cv.resultado!=='DESISTENTE');
  if (!convs.length){ toast('Nenhum convocado para copiar.', true); return; }
  const cab = ['CPF','Nome','Tipo','Curso','Modalidade','Chamada'];
  const linhas = convs.map(cv=>[
    cpfFormatado(cv.cpf), cv.nome||'', cv.curso_tipo||'', cv.curso_nome||'',
    cv.modalidade_convocacao||'', ch.numero
  ].join('\t'));
  const texto = [cab.join('\t'), ...linhas].join('\n');
  const semTipo = convs.filter(cv=>!cv.curso_tipo).length;
  let msg = `${convs.length} registro(s) copiado(s) com CPF completo. Cole no sistema de formulários.`;
  if (semTipo) msg += ` (${semTipo} sem tipo de curso definido — defina no card do curso)`;
  copiarTabela(texto, `Dados para formulários — ${ch.numero}ª chamada`, msg);
};

// escapa texto para ir dentro de HTML
function esc(s){ return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

// Copia os dados do edital como TABELA HTML formatada (colar direto no SEI/Word),
// NO PADRÃO DO MODELO OFICIAL: colunas Ordem, CPF, Nome, Modalidade de convocação.
// Quem ocupa vaga NÃO-direta (remanejamento, desistência, não homologação, §37)
// recebe uma marca (n) ao lado da modalidade, e no RODAPÉ sai a legenda numerada,
// em fonte bem pequena, explicando a origem de cada vaga. As notas vêm do backend
// (/api/chamada/{id}/edital-notas), reconstruídas da trilha de logs — nada inventado.
window.copiarEditalTabela = async (chamadaId)=>{
  if (!chamadasDados) return;
  const ch = chamadasDados.chs.find(c=>c.id===chamadaId);
  if (!ch){ toast('Chamada não encontrada.', true); return; }
  const convs = ch.convocacoes.filter(cv=>cv.candidato_id && cv.resultado!=='DESISTENTE');
  if (!convs.length){ toast('Nenhum convocado para copiar.', true); return; }

  // busca as notas de origem (mapa {convocacao_id: nota}); se falhar, segue sem legenda
  let notasMap = {};
  try { notasMap = await api(`/api/chamada/${chamadaId}/edital-notas`) || {}; }
  catch(_){ notasMap = {}; }

  // numera as marcas na MESMA ordem das linhas (ordem da listagem = ordem do edital),
  // para a marca (n) ao lado do nome bater com o número da nota no rodapé.
  const legenda = [];            // [{n, texto}]
  const marcaDe = {};            // convocacao_id -> n
  convs.forEach(cv=>{
    const nota = notasMap[cv.id];
    if (nota){ const n = legenda.length + 1; marcaDe[cv.id] = n; legenda.push({n, texto: nota}); }
  });

  const thEstilo = 'border:1px solid #000;padding:4px 8px;text-align:center;font-weight:bold;background:#d9d9d9';
  const tdEstilo = 'border:1px solid #000;padding:4px 8px;text-align:center';
  const tdNome  = 'border:1px solid #000;padding:4px 8px;text-align:left';
  const cabs = ['Ordem','CPF','Nome','Modalidade de convocação'];
  const thead = '<tr>' + cabs.map(c=>`<th style="${thEstilo}">${esc(c)}</th>`).join('') + '</tr>';
  const tbody = convs.map((cv,i)=>{
    // a marca (n) vem DEPOIS DO NOME, como no modelo do edital
    const marca = marcaDe[cv.id] ? ` (${marcaDe[cv.id]})` : '';
    const cels = [
      [String(i+1), tdEstilo],
      [mascararCpf(cv.cpf), tdEstilo],
      [(cv.nome||'') + marca, tdNome],
      [cv.modalidade_convocacao||'', tdEstilo],
    ];
    return '<tr>' + cels.map(([v,st])=>`<td style="${st}">${esc(v)}</td>`).join('') + '</tr>';
  }).join('');
  const tabela = `<table style="border-collapse:collapse;border:1px solid #000;font-family:Arial,sans-serif;font-size:11pt"><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;

  // legenda no rodapé, fonte bem pequena (como no edital)
  let rodape = '';
  if (legenda.length){
    const itens = legenda.map(l=>`<p style="margin:1px 0">(${l.n}) ${esc(l.texto)}</p>`).join('');
    rodape = `<div style="font-family:Arial,sans-serif;font-size:7.5pt;text-align:justify;margin-top:6px">${itens}</div>`;
  }
  const html = tabela + rodape;

  // versão texto (fallback) — tabular + legenda abaixo
  const texto = [cabs.join('\t'),
    ...convs.map((cv,i)=>[i+1, mascararCpf(cv.cpf),
      (cv.nome||'') + (marcaDe[cv.id]?` (${marcaDe[cv.id]})`:''),
      cv.modalidade_convocacao||''].join('\t'))]
    .join('\n')
    + (legenda.length ? '\n\n' + legenda.map(l=>`(${l.n}) ${l.texto}`).join('\n') : '');

  try {
    await navigator.clipboard.write([new ClipboardItem({
      'text/html': new Blob([html], {type:'text/html'}),
      'text/plain': new Blob([texto], {type:'text/plain'}),
    })]);
    const extra = legenda.length ? ` com ${legenda.length} nota(s) de origem no rodapé` : '';
    toast(`${convs.length} registro(s) copiados como tabela${extra}. Cole direto no SEI.`);
  } catch(e){
    // fallback: mostra a tabela renderizada num modal, para o usuário selecionar e copiar
    modal(`<h2>Tabela do edital — ${ch.numero}ª chamada</h2>
      <p class="hint">Seu navegador não permitiu copiar automaticamente. Selecione a tabela abaixo (clique e arraste) e copie com Ctrl+C, depois cole no SEI:</p>
      <div style="overflow:auto;max-height:60vh">${html}</div>`, true);
  }
};

function renderChamadas(){
  const {chs, cursos} = chamadasDados;
  const cont = $('#chamadasLista');
  const acao = $('#chamadasAcao');
  const filtro = $('#chamadasCursoFiltro').value;

  if (!cursos.length){
    acao.innerHTML = '';
    cont.innerHTML = '<p class="vazio">Nenhum curso importado ainda.</p>';
    return;
  }

  // botão de conveniência: gerar a próxima chamada de todos os cursos de uma vez
  acao.innerHTML = `<button class="btn-ghost" onclick="gerarChamadaTodos()">Gerar próxima de todos os cursos</button>`;

  // agrupa as chamadas de matrícula por curso
  const matriculas = chs.filter(c=>c.tipo==='MATRICULA');
  const porCurso = {};
  matriculas.forEach(ch=>{ (porCurso[ch.curso_nome] = porCurso[ch.curso_nome] || []).push(ch); });

  // cursos a exibir: todos, ou só o filtrado
  let listaCursos = cursos.slice().sort((a,b)=>a.nome.localeCompare(b.nome));
  if (filtro) listaCursos = listaCursos.filter(c=>c.nome===filtro);

  cont.innerHTML = listaCursos.map(curso=>{
    const cor = corCurso(curso.nome);
    const chamadasCurso = (porCurso[curso.nome] || []).slice().sort((a,b)=>a.numero-b.numero);
    const temChamada = chamadasCurso.length > 0;
    // há alguma chamada deste curso em montagem?
    const emMontagem = chamadasCurso.find(ch=>ch.em_montagem);

    // botões do cabeçalho do curso
    let btns;
    if (emMontagem){
      // enquanto monta, só dá para continuar a montagem (o botão some)

      btns = `<span class="num tag-montagem">Montando a ${emMontagem.numero}ª chamada por consulta…</span>`;
    } else if (!temChamada){
      btns = `<button class="btn-primary" onclick="gerarPrimeiraChamada(${curso.id})">Gerar 1ª chamada</button>`;
    } else {
      // 2ª em diante: dois caminhos (de uma vez OU por consulta)
      btns = `<button class="btn-primary" onclick="gerarProximaChamada(${curso.id})">Gerar próxima (de uma vez)</button>
              <button class="btn-ghost" onclick="iniciarConsulta(${curso.id})">Montar por consulta</button>`;
    }

    const blocos = temChamada ? chamadasCurso.map(ch=>{
      if (ch.em_montagem) return blocoConsulta(ch);
      const pendentes = ch.convocacoes.filter(cv=>!cv.resultado && cv.candidato_id);
      const btnHomologar = (ch.corrigivel && pendentes.length)
        ? `<button class="btn-ghost" onclick="homologarTodosChamada(${ch.id})">✓ Homologar todos os pendentes (${pendentes.length})</button>`
        : '';
      return `
      <div class="chamada-bloco">
        <header>
          <div class="chamada-titulo">
            <h4>${ch.numero}ª chamada</h4>
            ${resumoChamada(ch)}
          </div>
          <div class="chamada-acoes">
            <span class="chamada-data">${dataBR(ch.criado_em)}</span>
            <button class="btn-ghost btn-ico" title="Copiar nome, curso, modalidade, e-mail e telefone dos convocados" onclick="copiarContatos(${ch.id})">${ico('copia')} Copiar contatos</button>
            <button class="btn-ghost btn-ico" title="Copiar tabela para o edital: nome, CPF mascarado, curso, modalidade e resultado" onclick="copiarDadosEdital(${ch.id})">${ico('documento')} Copiar dados edital</button>
            <button class="btn-ghost btn-ico" title="Copiar como TABELA formatada (Ordem, Nome, CPF, Modalidade, Motivo) para colar direto no SEI" onclick="copiarEditalTabela(${ch.id})">${ico('documento')} Copiar edital (tabela)</button>
            <button class="btn-ghost btn-ico" title="Copiar para o sistema de formulários (TSV): CPF completo, Nome, Tipo, Curso, Modalidade, Chamada" onclick="copiarFormularios(${ch.id})">${ico('copia')} Copiar p/ formulários</button>
            ${btnHomologar}
            ${ch.excluivel ? `<button class="btn-excluir so-admin" onclick="excluirChamada(${ch.id}, ${ch.numero})">－ Excluir chamada</button>` : ''}
          </div>
        </header>
        <div class="tabela-scroll">
          <table class="grid">
            <tr><th>Candidato</th><th>Inscrição</th><th>Modalidade</th><th>Resultado</th><th>Registrar</th></tr>
            ${ch.convocacoes.filter(cv=>cv.resultado!=='DESISTENTE' || true).map(cv=>linhaConv(cv, ch.corrigivel)).join('')}
          </table>
        </div>
      </div>`;
    }).join('')
      : '<p class="vazio" style="margin:8px 0">Nenhuma chamada gerada para este curso.</p>';

    return `
    <div class="curso-chamadas-bloco" style="border-left:5px solid ${cor.borda}">
      <div class="panel-head">
        <h3 style="color:${cor.texto};margin:0">${curso.nome}</h3>
        <div class="panel-head-acoes">${btns}</div>
      </div>
      ${blocos}
    </div>`;
  }).join('');
}

// Bloco de uma chamada EM MONTAGEM (fluxo de consulta de interesse).
function blocoConsulta(ch){
  const emConsulta = ch.convocacoes.filter(cv=>cv.resultado==='EM_CONSULTA');
  const respondidos = ch.convocacoes.filter(cv=>cv.resultado!=='EM_CONSULTA');
  const podePublicar = emConsulta.length === 0;

  const linhas = ch.convocacoes.map(cv=>{
    const reman = cv.modalidade_original && cv.modalidade_convocacao!==cv.modalidade_original
      ? ` <span class="tarja t-carimbo">remanej. de ${cv.modalidade_original}</span>` : '';
    let estado, acoes;
    if (cv.resultado === 'EM_CONSULTA'){
      estado = '<span class="tarja t-espera">Em consulta</span>';
      acoes = `<div class="acoes-consulta">
          <button class="btn-mini btn-ok" title="Tem interesse" onclick="responderConsulta(${cv.id},'INTERESSE')">${ico('check',16)}</button>
          <button class="btn-mini btn-neutro" title="Não respondeu ao contato" onclick="responderConsulta(${cv.id},'NAO_RESPONDEU')">—</button>
          <button class="btn-mini btn-no" title="Desistiu da vaga" onclick="responderConsulta(${cv.id},'DESISTIU')">${ico('x',16)}</button>
        </div>`;
    } else if (cv.resultado === 'DESISTENTE'){
      estado = '<span class="tarja t-erro">Desistiu</span>';
      const termo = cv.termo_link
        ? `<a href="${cv.termo_link}" target="_blank" class="termo-link" title="Abrir termo">termo</a>
           <button class="btn-mini" title="Editar link do termo" onclick="editarTermo(${cv.id}, ${JSON.stringify(cv.termo_link)})">${ico('lapis')}</button>`
        : `<button class="btn-termo-pendente btn-ico" onclick="editarTermo(${cv.id}, null)">${ico('alerta',14)} termo pendente</button>`;
      acoes = `<div class="acoes-consulta">
          ${termo}
          <button class="btn-mini" title="Desfazer" onclick="desfazerConsulta(${cv.id})">${ico('desfazer')}</button>
        </div>`;
    } else if (cv.resultado === 'CONVOCADO_NR'){
      estado = '<span class="tarja t-carimbo">Não respondeu (convocado)</span>';
      acoes = `<button class="btn-mini btn-no" title="Marcar desistência (puxa o próximo)" onclick="desistirMontagem(${cv.id})">${ico('x',16)}</button>
        <button class="btn-mini" title="Desfazer" onclick="desfazerConsulta(${cv.id})">${ico('desfazer')}</button>`;
    } else {
      // resultado NULL = convocado (manifestou interesse, ou convocado direto na 1ª)
      estado = '<span class="tarja t-ok">Convocado</span>';
      acoes = `<button class="btn-mini btn-no" title="Marcar desistência (puxa o próximo)" onclick="desistirMontagem(${cv.id})">${ico('x',16)}</button>
        <button class="btn-mini" title="Desfazer" onclick="desfazerConsulta(${cv.id})">${ico('desfazer')}</button>`;
    }
    return `<tr>
      <td><span class="nome-link" onclick="ficha(${cv.candidato_id})">${cv.nome}</span></td>
      <td class="num">${cv.inscricao}</td>
      <td><span class="tarja ${cv.modalidade_convocacao==='AC'?'t-neutro':'t-carimbo'}">${cv.modalidade_convocacao}</span>${reman}</td>
      <td>${estado}</td>
      <td>${acoes}</td></tr>`;
  }).join('');

  const btnPublicar = podePublicar
    ? `<button class="btn-primary" onclick="publicarChamada(${ch.id}, ${ch.numero})">Publicar ${ch.numero}ª chamada</button>`
    : `<span class="num" title="Responda todas as consultas antes de publicar">${emConsulta.length} ainda em consulta</span>`;
  const btnCancelar = `<button class="btn-excluir" onclick="cancelarMontagem(${ch.id}, ${ch.numero})">－ Cancelar montagem</button>`;
  // Na montagem o operador já precisa dos contatos para avisar os convocados.
  const btnContatos = `<button class="btn-ghost btn-ico" title="Copiar nome, curso, modalidade, e-mail e telefone dos convocados" onclick="copiarContatos(${ch.id})">${ico('copia')} Copiar contatos</button>`;

  return `
  <div class="chamada-bloco em-montagem">
    <header>
      <div class="chamada-titulo">
        <h4>${ch.numero}ª chamada <span class="tag-montagem">em montagem</span></h4>
      </div>
      <div class="chamada-acoes">${btnContatos}${btnPublicar}${btnCancelar}</div>
    </header>
    <p class="hint" style="margin:4px 0 10px">${emConsulta.length
      ? 'Consulte cada candidato em consulta: marque <b>Interesse</b> (entra na chamada) ou <b>Desistiu</b> (sai do processo e o próximo da fila entra em consulta). Ao terminar, publique a chamada.'
      : 'Os candidatos abaixo estão <b>convocados</b>. Se alguém já formalizou <b>desistência</b>, clique em ✗ para marcá-la: o próximo elegvel entra em consulta. Ao terminar, publique a chamada.'}</p>
    <div class="tabela-scroll">
      <table class="grid">
        <tr><th>Candidato</th><th>Inscrição</th><th>Modalidade</th><th>Situação</th><th>Ação</th></tr>
        ${linhas}
      </table>
    </div>
  </div>`;
}

$('#chamadasCursoFiltro').onchange = renderChamadas;

// Resumo de uma chamada: total de convocados, homologados e não homologados.
// Os DESISTENTES ficam FORA da contagem (foram consultados e recusaram, não são
// convocações reais), embora continuem visíveis na lista. Não homologados agrupa
// indeferido + não compareceu + não realizou.
function resumoChamada(ch){
  // considera só quem tem candidato e NÃO é desistente
  const convs = ch.convocacoes.filter(cv=>cv.candidato_id && cv.resultado!=='DESISTENTE');
  const total = convs.length;
  const homolog = convs.filter(cv=>cv.resultado==='HOMOLOGADO').length;
  const naoHomolog = convs.filter(cv=>['INDEFERIDO','NAO_COMPARECEU','NAO_REALIZOU'].includes(cv.resultado)).length;
  const pendentes = convs.filter(cv=>!cv.resultado).length;
  const partes = [`<b>${total}</b> convocados`, `<b class="r-ok">${homolog}</b> homologados`,
                  `<b class="r-no">${naoHomolog}</b> não homologados`];
  if (pendentes) partes.push(`<b class="r-pend">${pendentes}</b> pendentes`);
  return `<div class="chamada-resumo">${partes.join(' <span class="sep">|</span> ')}</div>`;
}

function linhaConv(cv, corrigivel){
  const reman = cv.modalidade_original && cv.modalidade_convocacao!==cv.modalidade_original
    ? ` <span class="tarja t-carimbo">remanej. de ${cv.modalidade_original}</span>` : '';
  let acoes;
  if (cv.resultado){
    acoes = corrigivel
      ? `<button class="btn-corrigir" onclick="corrigir(${cv.id})">↺ Corrigir</button>`
      : '<span class="tag-publicado" title="Chamada selada por chamadas posteriores">publicado</span>';
  } else {
    acoes = `<div class="acoes-result">
        <button onclick="resMat(${cv.id},'HOMOLOGADO')">Homologar</button>
        <button onclick="resMat(${cv.id},'INDEFERIDO')">Indeferir</button>
        <button onclick="resMat(${cv.id},'NAO_COMPARECEU')">Não compareceu</button>
        <button onclick="resMat(${cv.id},'DESISTENTE')">Desistente</button>
      </div>`;
  }
  return `<tr>
    <td><span class="nome-link" onclick="ficha(${cv.candidato_id})">${cv.nome}</span></td>
    <td class="num">${cv.inscricao}</td>
    <td><span class="tarja ${cv.modalidade_convocacao==='AC'?'t-neutro':'t-carimbo'}">${cv.modalidade_convocacao}</span>${reman}</td>
    <td>${cv.resultado ? tarjaResultado(cv.resultado, cv.termo_link) : '<span class="tarja t-espera">Aguardando</span>'}${btnTermoPublicada(cv)}</td>
    <td>${acoes}</td></tr>`;
}

// Botão de termo numa chamada JÁ PUBLICADA: só para quem desistiu. Permite
// anexar o termo que chegou depois, ou editar/trocar o link já salvo.
function btnTermoPublicada(cv){
  if (cv.resultado !== 'DESISTENTE') return '';
  return cv.termo_link
    ? ` <button class="btn-mini" title="Editar o link do termo de desistência" onclick="editarTermo(${cv.id}, ${JSON.stringify(cv.termo_link)})">${ico('lapis')}</button>`
    : ` <button class="btn-termo-pendente btn-ico" title="Anexar o termo de desistência (chegou depois)" onclick="editarTermo(${cv.id}, null)">${ico('alerta',14)} anexar termo</button>`;
}
function tarjaResultado(r, termoLink){
  // Desistente com termo anexado vira um link clicável que abre o documento.
  if (r === 'DESISTENTE' && termoLink){
    return `<a href="${termoLink}" target="_blank" class="tarja t-erro tarja-link" title="Abrir termo de desistência">Desistente</a>`;
  }
  const map = {HOMOLOGADO:['t-ok','Homologado'], INDEFERIDO:['t-erro','Indeferido'],
    NAO_COMPARECEU:['t-erro','Não compareceu'], NAO_REALIZOU:['t-erro','Não realizou'],
    DESISTENTE:['t-erro','Desistente']};
  const [cls,txt] = map[r] || ['t-neutro', r];
  return `<span class="tarja ${cls}">${txt}</span>`;
}
window.resMat = async (id, res)=>{
  await api(`/api/convocacao/${id}/resultado`, {method:'POST', body:form({resultado:res})});
  toast(`Matrícula: ${res.toLowerCase()}.`); carregarChamadas();
};

// Homologa todos os convocados PENDENTES de uma chamada de matrícula, de uma vez.
// Só aparece na última chamada (corrigível). Pede confirmação com a quantidade.
window.homologarTodosChamada = async (chamadaId)=>{
  // localiza a chamada nos dados carregados e pega os pendentes
  const ch = (chamadasDados.chs || []).find(c=>c.id===chamadaId);
  if (!ch){ toast('Chamada não encontrada, recarregue a página.', true); return; }
  const pendentes = ch.convocacoes.filter(cv=>!cv.resultado && cv.candidato_id);
  if (!pendentes.length){ toast('Não há pendentes nesta chamada.', true); return; }

  if (!confirm(`Homologar todos os ${pendentes.length} candidatos pendentes da `
    + `${ch.numero}ª chamada? Isso registra a matrícula como HOMOLOGADA para cada um. `
    + 'Quem já tem resultado não é alterado. Você pode corrigir individualmente depois.')) return;

  let ok = 0, erros = 0;
  for (const cv of pendentes){
    try{
      await api(`/api/convocacao/${cv.id}/resultado`, {method:'POST', body:form({resultado:'HOMOLOGADO'})});
      ok++;
    }catch(_){ erros++; }
  }
  toast(erros ? `${ok} homologados, ${erros} com erro.` : `${ok} matrículas homologadas.`, erros>0);
  carregarChamadas();
};
window.corrigir = async (id)=>{
  if (!confirm('Desfazer o resultado registrado desta convocação? '
    + 'Todos os efeitos (matrícula, bloqueio de cotas, situação da vaga) serão revertidos, '
    + 'e a convocação volta para "Aguardando".')) return;
  try{
    const r = await api(`/api/convocacao/${id}/corrigir`, {method:'POST'});
    toast(`Resultado "${r.resultado_desfeito.toLowerCase()}" desfeito.`);
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};
window.gerarPrimeiraChamada = async (cursoId)=>{
  try{
    const r = await api(`/api/processos/${processoAtual}/cursos/${cursoId}/primeira-chamada`, {method:'POST'});
    const preenchidas = r.convocacoes.filter(x=>x.candidato).length;
    toast(`1ª chamada gerada: ${preenchidas} convocações.`); carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};
window.gerarProximaChamada = async (cursoId)=>{
  try{
    const r = await api(`/api/processos/${processoAtual}/cursos/${cursoId}/chamada`, {method:'POST'});
    const preenchidas = r.convocacoes.filter(x=>x.candidato).length;
    toast(`${r.numero}ª chamada: ${preenchidas} convocações geradas.`); carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};
window.gerarChamadaTodos = async ()=>{
  if (!confirm('Gerar a próxima chamada de TODOS os cursos de uma vez? '
    + 'Cada curso avança sua própria numeração. Cursos com verificação pendente serão pulados.')) return;
  try{
    const r = await api(`/api/processos/${processoAtual}/chamada-todos`, {method:'POST'});
    let msg = `${r.feitos.length} curso(s) com nova chamada.`;
    if (r.pulados.length) msg += ` ${r.pulados.length} pulado(s) (verificação pendente).`;
    toast(msg, r.pulados.length>0);
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

// ---- Fluxo de consulta de interesse (2ª chamada em diante) ----
window.iniciarConsulta = async (cursoId)=>{
  if (!confirm('Montar a próxima chamada por consulta de interesse? O sistema vai '
    + 'colocar o próximo elegível de cada vaga “em consulta”, e você marca um a um se '
    + 'tem interesse ou desistiu. A chamada só vira oficial quando você publicar.')) return;
  try{
    await api(`/api/processos/${processoAtual}/cursos/${cursoId}/consulta/iniciar`, {method:'POST'});
    toast('Montagem iniciada. Consulte cada candidato.');
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

window.responderConsulta = async (convId, resposta)=>{
  // desistência é definitiva (sai do processo): confirma
  if (resposta === 'DESISTIU'){
    if (!confirm('Registrar DESISTÊNCIA deste candidato? Ele sai do processo por completo '
      + '(desiste da cota E da AC) e não será mais convocado. O próximo da fila entra em '
      + 'consulta. Você pode desfazer enquanto a chamada não for publicada.')) return;
  }
  try{
    const r = await api(`/api/consulta/${convId}/responder`, {method:'POST', body:form({resposta})});
    if (resposta === 'DESISTIU'){
      toast(r.proximo ? `Desistência registrada. Próximo em consulta: ${r.proximo}.`
                      : 'Desistência registrada. Não há mais ninguém na fila desta vaga.');
    } else if (resposta === 'NAO_RESPONDEU'){
      toast('Registrado: não respondeu ao contato. Convocado mesmo assim (sem termo de desistência).');
    } else {
      toast('Interesse registrado: candidato convocado.');
    }
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

window.desistirMontagem = async (convId)=>{
  if (!confirm('Registrar DESISTÊNCIA deste convocado? Ele sai do processo por completo '
    + '(desiste da cota E da AC) e não será mais convocado. O próximo elegvel entra em '
    + 'consulta nesta chamada. Você pode desfazer enquanto a chamada não for publicada.')) return;
  try{
    const r = await api(`/api/convocacao/${convId}/desistir-montagem`, {method:'POST', body:form({})});
    toast(r.proximo ? `Desistência registrada. Próximo em consulta: ${r.proximo}.`
                    : 'Desistência registrada. Não há mais ninguém na fila desta vaga.');
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

window.desfazerConsulta = async (convId)=>{
  try{
    await api(`/api/consulta/${convId}/desfazer`, {method:'POST'});
    toast('Resposta desfeita; candidato volta a consulta.');
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

// Adiciona/edita o link do termo de desistência (documento externo, ex.: Drive).
// Funciona na chamada (em montagem ou publicada) e também na ficha: se
// recarregarFichaId for passado, reabre a ficha daquele candidato após salvar.
window.editarTermo = async (convId, linkAtual, recarregarFichaId=null)=>{
  const link = prompt('Cole o link do termo de desistência (ex.: link do PDF no '
    + 'Google Drive). Deixe em branco para remover o link.', linkAtual || '');
  if (link === null) return;  // cancelou
  try{
    await api(`/api/convocacao/${convId}/termo`, {method:'POST', body:form({link})});
    toast(link.trim() ? 'Termo anexado.' : 'Link do termo removido.');
    if (recarregarFichaId) ficha(recarregarFichaId);
    else carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

window.cancelarMontagem = async (chamadaId, numero)=>{
  if (!confirm(`Cancelar a montagem da ${numero}ª chamada? Todas as respostas que você `
    + 'já deu (interesse, não respondeu, desistência) serão descartadas, e o curso volta '
    + 'como se você não tivesse iniciado esta chamada. Esta ação não pode ser desfeita.')) return;
  try{
    await api(`/api/chamada/${chamadaId}/excluir`, {method:'POST'});
    toast(`Montagem da ${numero}ª chamada cancelada.`);
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

window.publicarChamada = async (chamadaId, numero)=>{
  if (!confirm(`Publicar a ${numero}ª chamada? Depois de publicada, ela vira oficial: `
    + 'os que manifestaram interesse ficam convocados aguardando matrícula, e as '
    + 'desistências ficam registradas. Não dá mais para desfazer pela montagem.')) return;
  try{
    const r = await api(`/api/chamada/${chamadaId}/publicar`, {method:'POST'});
    toast(`${r.numero}ª chamada publicada.`);
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};
window.excluirChamada = async (id, numero)=>{
  if (!confirm(`Excluir a ${numero}ª chamada inteira? `
    + 'Todos os resultados registrados nela serão desfeitos (matrículas, eliminações, '
    + 'convocações), e as vagas voltam ao estado anterior. Esta ação não pode ser desfeita.')) return;
  try{
    const r = await api(`/api/chamada/${id}/excluir`, {method:'POST'});
    toast(`${r.numero_excluido}ª chamada excluída.`);
    carregarChamadas();
  }catch(e){
    let msg = e.message;
    try{ msg = JSON.parse(e.message).detail || msg; }catch(_){}
    toast(msg, true);
  }
};

// ---- Vagas ----
let vagasDados = [];  // todas as vagas carregadas do servidor

// ordem das modalidades para agrupar a numeração das vagas (AC primeiro)
const ORDEM_MODALIDADES = ['AC','LB_PPI','LB_EP','LB_Q','LB_PcD','LI_PPI','LI_EP','LI_Q','LI_PcD','V_EFA','V_PcD'];

async function carregarVagas(){
  vagasDados = await api(`/api/processos/${processoAtual}/vagas`);

  // popular o filtro de curso (uma vez), preservando a seleção
  const cursos = [...new Set(vagasDados.map(v=>v.curso_nome))].filter(Boolean).sort();
  const sel = $('#vagasCursoFiltro');
  const atual = sel.value;
  sel.innerHTML = '<option value="">Todos os cursos</option>' +
    cursos.map(c=>`<option value="${c}">${c}</option>`).join('');
  sel.value = atual;

  renderVagas();
}

function renderVagas(){
  const cont = $('#vagasCursos');
  const filtro = $('#vagasCursoFiltro').value;
  if (!vagasDados.length){ cont.innerHTML = '<p class="vazio">Nenhuma vaga.</p>'; return; }

  // agrupa por curso
  const porCurso = {};
  vagasDados.forEach(v=>{ (porCurso[v.curso_nome] = porCurso[v.curso_nome] || []).push(v); });

  // ordena os cursos por nome; se houver filtro, só aquele
  let nomesCursos = Object.keys(porCurso).sort();
  if (filtro) nomesCursos = nomesCursos.filter(n=>n===filtro);

  cont.innerHTML = nomesCursos.map(nome=>{
    const cor = corCurso(nome);
    // ordena as vagas do curso por modalidade (ORDEM_MODALIDADES) e, dentro, por id
    const vagas = porCurso[nome].slice().sort((a,b)=>{
      const ia = ORDEM_MODALIDADES.indexOf(a.modalidade_original);
      const ib = ORDEM_MODALIDADES.indexOf(b.modalidade_original);
      if (ia !== ib) return (ia<0?999:ia) - (ib<0?999:ib);
      return a.id - b.id;
    });
    // numera 1..N por curso
    const linhas = vagas.map((v,i)=>{
      // 'atual' com nota da última matrícula só quando ela difere da atual
      const ultMat = (v.modalidade_ultima_matricula && v.modalidade_ultima_matricula !== v.modalidade_atual)
        ? `<div class="vaga-ultmat">últ. matrícula: ${v.modalidade_ultima_matricula}</div>` : '';
      return `<tr>
      <td class="num">${i+1}</td>
      <td><span class="tarja t-neutro">${v.modalidade_original}</span></td>
      <td><span class="tarja t-carimbo">${v.modalidade_atual}</span>${ultMat}</td>
      <td>${v.cand_nome ? `<span class="nome-link" onclick="ficha(${v.candidato_atual_id})">${v.cand_nome}</span>` : '<span class="vazio">livre</span>'}</td>
      <td>${statusVaga(v.status, v.sem_elegivel)}</td>
      <td>${v.status==='PREENCHIDA' ? `<button class="btn-liberar" onclick="liberar(${v.id})">Liberar (pós-aulas)</button>` : '—'}</td>
    </tr>`;
    }).join('');
    return `
    <div class="vagas-curso-bloco" style="border-left:5px solid ${cor.borda}">
      <h3 style="color:${cor.texto}">${nome} <span class="num" style="font-weight:400">(${vagas.length} vagas)</span></h3>
      <div class="tabela-scroll">
        <table class="grid">
          <tr><th>Vaga</th><th>Original</th><th>Atual</th><th>Ocupante</th><th>Status</th><th>Ação</th></tr>
          ${linhas}
        </table>
      </div>
    </div>`;
  }).join('');
}

$('#vagasCursoFiltro').onchange = renderVagas;
function statusVaga(s, semElegivel){
  // vaga livre que esgotou a lista de espera ganha um aviso próprio
  if (semElegivel && (s==='ABERTA' || s==='LIBERADA')){
    return `<span class="tarja t-erro" title="Não há mais candidatos elegíveis para esta vaga no momento">Sem elegível (lista esgotada)</span>`;
  }
  const m = {ABERTA:['t-espera','Aberta'], PREENCHIDA:['t-ok','Preenchida'], LIBERADA:['t-carimbo','Liberada']};
  const [c,t] = m[s]||['t-neutro',s]; return `<span class="tarja ${c}">${t}</span>`;
}
window.liberar = async (id)=>{
  if (!confirm('Liberar esta vaga por DESISTÊNCIA APÓS O INÍCIO das aulas? O candidato '
    + 'que ocupava a vaga passa para “Desistiu após início” e a vaga reabre pela '
    + 'modalidade da última matrícula, para o próximo da fila.')) return;
  await api(`/api/vaga/${id}/liberar`, {method:'POST'});
  toast('Vaga liberada; candidato marcado como “Desistiu após início”.'); carregarVagas();
};

// ---- Log ----
let logDados = [];   // registros carregados do servidor (já filtrados por ação/chamada)

async function carregarLog(){
  // popula o seletor de chamadas com os números existentes (uma vez por carga)
  try{
    const nums = await api(`/api/processos/${processoAtual}/chamadas-numeros`);
    const selC = $('#logChamada');
    const atual = selC.value;
    selC.innerHTML = '<option value="">Todas as chamadas</option>' +
      nums.map(n=>`<option value="${n}">${n}ª chamada</option>`).join('');
    selC.value = atual; // preserva a seleção se ainda existir
  }catch(_){}

  const acao = $('#logFiltro').value;
  const chamada = $('#logChamada').value;
  let url = `/api/processos/${processoAtual}/log`;
  const qs = [];
  if (acao) qs.push(`acao=${acao}`);
  if (chamada) qs.push(`chamada=${chamada}`);
  if (qs.length) url += '?' + qs.join('&');

  logDados = await api(url);
  renderLog();
}

function renderLog(){
  const busca = ($('#logBusca').value || '').trim().toLowerCase();
  const cont = $('#logLista');
  // filtro por nome acontece aqui, na tela, sobre o que veio do servidor
  const logs = busca
    ? logDados.filter(l => (l.cand_nome || '').toLowerCase().includes(busca))
    : logDados;

  if (!logs.length){ cont.innerHTML = '<p class="vazio">Sem registros.</p>'; return; }
  cont.innerHTML = logs.map(l=>{
    // só as linhas de chamada de MATRÍCULA ganham o sufixo com o número da chamada
    const sufixoChamada = (l.chamada_tipo === 'MATRICULA' && l.chamada_numero)
      ? ` <span class="log-chamada">(${l.chamada_numero}ª chamada)</span>` : '';
    const cursoTag = l.curso_nome ? ` ${chipCurso(l.curso_nome)}` : '';
    // link do termo de desistência nas linhas de ação DESISTENTE que têm termo
    const termoTag = (l.acao === 'DESISTENTE' && l.termo_link)
      ? ` <a href="${l.termo_link}" target="_blank" class="termo-link" title="Abrir termo">termo</a>` : '';
    return `
    <div class="log-item">
      <div><span class="log-acao a-${l.acao}">${l.acao.replace(/_/g,' ')}</span></div>
      <div class="log-motivo">${l.cand_nome?`<b>${l.cand_nome}</b>${cursoTag} — `:''}${l.motivo}${sufixoChamada}${termoTag}
        <div class="num" style="font-size:.75rem;color:var(--tinta-suave)">${dataBR(l.criado_em)}${autorTag(l.autor)}</div>
      </div>
    </div>`;
  }).join('');
}

// Filtros SEPARADOS: mexer num zera os outros dois, e recarrega.
$('#logFiltro').onchange = ()=>{
  $('#logChamada').value = '';
  $('#logBusca').value = '';
  carregarLog();
};
$('#logChamada').onchange = ()=>{
  $('#logFiltro').value = '';
  $('#logBusca').value = '';
  carregarLog();
};
$('#logBusca').oninput = ()=>{
  // ao começar a buscar por nome, zera os selects e filtra na tela (sem recarregar)
  if ($('#logBusca').value){
    if ($('#logFiltro').value || $('#logChamada').value){
      $('#logFiltro').value = '';
      $('#logChamada').value = '';
      carregarLog();  // recarrega tudo (sem filtros de servidor) e depois filtra por nome
      return;
    }
  }
  renderLog();
};

// ---- Regras (tabela única, editável) ----
let regrasOrdem = {};      // {origem: [destinos]}
let regrasModalidades = []; // modalidades válidas p/ os seletores
let regrasEditando = false;
const MAX_PASSOS = 8;

async function carregarRegras(){
  const r = await api('/api/remanejamento');
  regrasOrdem = r.ordem;
  regrasModalidades = r.modalidades;
  regrasEditando = false;
  renderRegras();
}

function renderRegras(){
  const origens = Object.keys(regrasOrdem);
  const head = `<tr><th>Vaga sobra em</th>${[...Array(MAX_PASSOS)].map((_,i)=>`<th>${i+1}º</th>`).join('')}</tr>`;
  let corpo;
  if (!regrasEditando){
    corpo = origens.map(m=>`<tr><td>${m}</td>${
      regrasOrdem[m].map(d=>`<td>${d}</td>`).join('')
    }${'<td>—</td>'.repeat(Math.max(0,MAX_PASSOS-regrasOrdem[m].length))}</tr>`).join('');
  } else {
    const opc = (sel)=>`<option value="">—</option>` +
      regrasModalidades.map(m=>`<option value="${m}" ${m===sel?'selected':''}>${m}</option>`).join('');
    corpo = origens.map(m=>{
      const destinos = regrasOrdem[m];
      const cels = [...Array(MAX_PASSOS)].map((_,i)=>
        `<td><select data-origem="${m}" data-passo="${i}">${opc(destinos[i]||'')}</select></td>`).join('');
      return `<tr><td>${m}</td>${cels}</tr>`;
    }).join('');
  }
  $('#ordemTabela').innerHTML = head + corpo;

  $('#regrasAcoes').innerHTML = regrasEditando
    ? `<button class="btn-primary" onclick="salvarRegras()">Salvar alterações</button>
       <button class="btn-ghost" onclick="carregarRegras()">Cancelar</button>`
    : `<button class="btn-ghost so-admin" onclick="editarRegras()">Editar tabela</button>`;
}

window.editarRegras = ()=>{ regrasEditando = true; renderRegras(); };

window.salvarRegras = async ()=>{
  // lê os selects e monta a nova ordem
  const nova = {};
  Object.keys(regrasOrdem).forEach(m=>nova[m]=[]);
  document.querySelectorAll('#ordemTabela select').forEach(sel=>{
    const origem = sel.dataset.origem;
    const val = sel.value;
    if (val) nova[origem].push(val);
  });
  await api('/api/remanejamento', {method:'POST', body:form({ordem: JSON.stringify(nova)})});
  toast('Tabela de remanejamento salva.');
  carregarRegras();
};

// ---- Administração: usuários + registro de acesso (só admin) ----
async function carregarAdmin(){
  if (!ehAdmin()) return;  // defesa extra (o backend também barra)
  await Promise.all([renderUsuarios(), renderAcessos()]);
}

async function renderUsuarios(){
  let us;
  try { us = await api('/api/usuarios'); }
  catch(e){ $('#usuariosTabela').innerHTML = '<tr><td>Sem acesso.</td></tr>'; return; }
  const linhas = us.map(u=>{
    const papel = u.perfil === 'admin' ? 'Administrador' : 'Operador';
    const estado = u.ativo ? '<span class="tarja t-ok">ativo</span>' : '<span class="tarja t-erro">inativo</span>';
    if (u.fixo){
      return `<tr>
        <td>${u.username}</td><td>${u.nome||'—'}</td><td>${papel}</td>
        <td><span class="tarja t-carimbo">fixo</span></td>
        <td><span class="num" title="Configurado no servidor; não editável por aqui">—</span></td></tr>`;
    }
    const acaoAtivar = u.ativo
      ? `<button class="btn-acao btn-no" title="Desativar o acesso deste usuário" onclick="alterarUsuario(${u.id},{ativo:'0'})">Desativar</button>`
      : `<button class="btn-acao btn-ok" title="Reativar o acesso deste usuário" onclick="alterarUsuario(${u.id},{ativo:'1'})">Reativar</button>`;
    const novoPerfil = u.perfil==='admin' ? 'operador' : 'admin';
    const rotuloPerfil = u.perfil==='admin' ? 'Tornar operador' : 'Tornar admin';
    return `<tr>
      <td>${u.username}</td><td>${u.nome||'—'}</td><td>${papel}</td><td>${estado}</td>
      <td class="acoes-usuario">
        <button class="btn-acao" title="Trocar a senha deste usuário" onclick="trocarSenhaUsuario(${u.id}, '${(u.username||'').replace(/'/g,"\\'")}')">Trocar senha</button>
        <button class="btn-acao" title="Alternar perfil admin/operador" onclick="alterarUsuario(${u.id},{perfil:'${novoPerfil}'})">${rotuloPerfil}</button>
        ${acaoAtivar}
      </td></tr>`;
  }).join('');
  $('#usuariosTabela').innerHTML =
    `<tr><th>Usuário</th><th>Nome</th><th>Perfil</th><th>Situação</th><th>Ações</th></tr>${linhas}`;
}

window.novoUsuario = ()=>{
  modal(`
    <h2>Novo usuário</h2>
    <div class="form-campo"><label>Usuário (login)</label>
      <input type="text" id="nuUsername" autocomplete="off"></div>
    <div class="form-campo"><label>Nome (opcional)</label>
      <input type="text" id="nuNome" autocomplete="off"></div>
    <div class="form-campo"><label>Senha (mínimo 6 caracteres)</label>
      <input type="password" id="nuSenha" autocomplete="new-password"></div>
    <div class="form-campo"><label>Perfil</label>
      <select id="nuPerfil"><option value="operador">Operador</option><option value="admin">Administrador</option></select></div>
    <button class="btn-primary" onclick="salvarNovoUsuario()">Criar usuário</button>
  `);
  setTimeout(()=>$('#nuUsername').focus(), 50);
};

window.salvarNovoUsuario = async ()=>{
  const body = form({
    username: $('#nuUsername').value.trim(),
    nome: $('#nuNome').value.trim(),
    senha: $('#nuSenha').value,
    perfil: $('#nuPerfil').value,
  });
  try {
    await api('/api/usuarios', {method:'POST', body});
    fecharModal(); toast('Usuário criado.'); renderUsuarios();
  } catch(e){ toast(detalhe(e), true); }
};

window.alterarUsuario = async (id, campos)=>{
  try {
    await api('/api/usuarios/'+id, {method:'POST', body:form(campos)});
    toast('Usuário atualizado.'); renderUsuarios();
  } catch(e){ toast(detalhe(e), true); }
};

window.trocarSenhaUsuario = (id, username)=>{
  const nova = prompt(`Nova senha para “${username}” (mínimo 6 caracteres):`);
  if (nova === null) return;
  if (nova.length < 6){ toast('A senha deve ter ao menos 6 caracteres.', true); return; }
  alterarUsuario(id, {senha: nova});
};

async function renderAcessos(){
  let acc;
  try { acc = await api('/api/acessos'); }
  catch(e){ $('#acessosTabela').innerHTML = '<tr><td>Sem acesso.</td></tr>'; return; }
  if (!acc.length){ $('#acessosTabela').innerHTML = '<tr><td class="vazio">Sem registros.</td></tr>'; return; }
  const rotulo = {LOGIN_OK:'Entrou', LOGOUT:'Saiu', LOGIN_FALHA:'Falha de login'};
  const classe = {LOGIN_OK:'t-ok', LOGOUT:'t-neutro', LOGIN_FALHA:'t-erro'};
  const linhas = acc.map(a=>`<tr>
    <td>${dataBR(a.criado_em)}</td>
    <td>${a.username||'—'}</td>
    <td><span class="tarja ${classe[a.evento]||'t-neutro'}">${rotulo[a.evento]||a.evento}</span></td>
    <td class="num">${a.ip||'—'}</td></tr>`).join('');
  $('#acessosTabela').innerHTML =
    `<tr><th>Data/hora</th><th>Usuário</th><th>Evento</th><th>IP</th></tr>${linhas}`;
}

// extrai o 'detail' de um erro da API (que vem como texto JSON do fetch)
function detalhe(e){
  try { return JSON.parse(e.message).detail || e.message; } catch(_){ return e.message; }
}

// ---- Consultas (busca global de candidato, no modal do topo) ----
let buscaTimer = null;
window.abrirConsulta = ()=>{
  modal(`
    <h2>Consultar candidato</h2>
    <p class="hint" style="margin:2px 0 10px">Busca em <b>todos os processos</b> por nome,
      número de inscrição ou CPF. Clique em um resultado para ver a ficha completa.</p>
    <input type="text" id="buscaCand" placeholder="Nome, inscrição ou CPF (mínimo 2 caracteres)"
           autocomplete="off" style="width:100%;padding:10px;font-size:1rem;box-sizing:border-box">
    <div id="buscaResultado" style="margin-top:10px"></div>
  `);
  const inp = $('#buscaCand');
  inp.addEventListener('input', ()=>{
    clearTimeout(buscaTimer);
    buscaTimer = setTimeout(()=>buscarCandidatos(inp.value), 300);
  });
  setTimeout(()=>inp.focus(), 50);
};

async function buscarCandidatos(q){
  const alvo = $('#buscaResultado');
  if (!alvo) return;  // modal pode ter sido fechado
  const termo = (q||'').trim();
  if (termo.length < 2){ alvo.innerHTML = ''; return; }
  let lista;
  try { lista = await api('/api/busca-candidatos?q='+encodeURIComponent(termo)); }
  catch(e){ alvo.innerHTML = '<p class="vazio">Erro na busca.</p>'; return; }
  if (!lista.length){ alvo.innerHTML = '<p class="vazio">Nenhum candidato encontrado.</p>'; return; }
  const linhas = lista.map(c=>{
    const contato = [c.email, c.telefone].filter(Boolean).join(' · ') || '—';
    return `<tr>
      <td><span class="nome-link" onclick="ficha(${c.id})">${c.nome}</span></td>
      <td class="num">${c.inscricao||'—'}</td>
      <td>${c.curso_nome||'—'}</td>
      <td>${c.processo_nome||'—'}</td>
      <td>${c.situacao_banca||'—'}</td>
      <td>${contato}</td></tr>`;
  }).join('');
  alvo.innerHTML = `
    <p class="hint" style="margin:10px 0 6px">${lista.length} resultado(s)${lista.length>=200?' (mostrando os 200 primeiros)':''}:</p>
    <div class="tabela-scroll"><table class="grid">
      <tr><th>Candidato</th><th>Inscrição</th><th>Curso</th><th>Processo</th><th>Situação</th><th>Contato</th></tr>
      ${linhas}
    </table></div>`;
}

// ---- Ficha do candidato ----
window.ficha = async (id)=>{
  const d = await api(`/api/candidato/${id}`);
  const c = d.candidato;
  let pos = ['ac','li_ep','li_ppi','li_q','li_pcd','lb_ep','lb_ppi','lb_q','lb_pcd','v_efa','v_pcd']
    .filter(k=>c['pos_'+k]!=null).map(k=>`${k.toUpperCase()}: ${c['pos_'+k]}`).join(' · ');
  // Quem a banca classificou em AC dentro das vagas não tem posição em lista de cota:
  // o que ordena é a posição geral. Mostra ela em vez de '—'.
  if (!pos) pos = (c.posicao_geral != null) ? `Geral: ${c.posicao_geral}` : '—';
  // rótulo da verificação conforme as listas do candidato (PPI -> hetero, Q -> documental)
  const temPPI = c.pos_lb_ppi != null || c.pos_li_ppi != null;
  const temQ = c.pos_lb_q != null || c.pos_li_q != null;
  let rotuloVerif = 'Heteroidentificação';
  if (temPPI && temQ) rotuloVerif = 'Hetero. / Análise documental';
  else if (temQ) rotuloVerif = 'Análise documental';
  modal(`
    <h2>${c.nome}</h2>
    <div class="ficha-linha"><span>Curso</span><span>${c.curso_nome||'—'}</span></div>
    <div class="ficha-linha"><span>Inscrição</span><span>${c.inscricao}</span></div>
    <div class="ficha-linha"><span>CPF</span><span>${c.cpf||'—'}</span></div>
    <div id="fichaContato" data-id="${c.id}"
         data-email="${(c.email||'').replace(/"/g,'&quot;')}"
         data-telefone="${(c.telefone||'').replace(/"/g,'&quot;')}">
      <div class="ficha-linha"><span>E-mail</span><span>${c.email||'—'}</span></div>
      <div class="ficha-linha"><span>Telefone</span>
        <span>${c.telefone||'—'}
          <button class="btn-acao btn-ico" style="margin-left:8px" onclick="editarContato()">${ico('lapis',13)} Editar contato</button>
        </span>
      </div>
    </div>
    <div class="ficha-linha"><span title="Resultado da banca na classificação: CLASSIFICADO ou LISTA DE ESPERA.">Situação banca</span><span>${c.situacao_banca}</span></div>
    <div class="ficha-linha"><span title="Modalidade (cota ou ampla concorrência) pela qual o candidato se inscreveu no processo.">Modalidade inscrição</span><span>${c.modalidade_inscricao||'—'}</span></div>
    <div class="ficha-linha"><span title="Modalidade em que a banca efetivamente classificou o candidato. Pode diferir da inscrição.">Modalidade classificação</span><span>${c.modalidade_classificacao||'—'}</span></div>
    <div class="ficha-linha"><span title="Nota final do candidato, conforme a classificação oficial da banca.">Nota</span><span>${c.nota??'—'}</span></div>
    <div class="ficha-linha"><span title="Posição do candidato em cada lista de modalidade em que ele figura, como veio da banca. Quem foi classificado em AC dentro das vagas não tem posição em lista de cota: mostra-se a posição geral (classificação por nota).">Classificação original (posições)</span><span>${pos}</span></div>
    <div class="ficha-linha"><span title="Situação na verificação de banca (heteroidentificação PPI ou análise documental Quilombola): se foi convocado e, se já julgado, o resultado.">${rotuloVerif}</span><span>${statusHetero(c)}</span></div>
    <div class="ficha-linha"><span title="Quando um candidato de cota é indeferido ou falta à verificação, ele perde o direito às cotas e passa a concorrer só em ampla concorrência (AC).">Cotas bloqueadas</span><span>${c.cotas_bloqueadas?'SIM':'não'}</span></div>
    <div class="ficha-linha"><span title="Marca se o candidato já usou a única oportunidade de ser chamado em cota de reserva (§19). Depois disso, ele não é remanejado para outra cota.">Já chamado em reserva</span><span>${c.ja_chamado_reserva?'SIM':'não'}</span></div>
    <div class="ficha-linha"><span title="Indica se a matrícula do candidato já foi efetivada no sistema.">Matriculado</span><span>${c.matriculado?'SIM':'não'}</span></div>
    <div class="ficha-linha"><span title="Modalidade (cota ou ampla concorrência) em que a matrícula foi efetivada. Pode diferir da classificação original em caso de remanejamento.">Modalidade da matrícula</span><span>${c.modalidade_matricula||'—'}</span></div>
    <div class="ficha-linha"><span title="Situação atual do candidato no fluxo do processo (aguardando, convocado, matriculado, desistente, etc.).">Situação atual</span><span><b>${c.situacao_atual}</b></span></div>
    ${linhaChance(d.chance)}
    ${linhaTermoFicha(c, d.candidato.desistencia_conv_id)}
    <h2 style="font-size:1rem;margin-top:20px">Histórico</h2>
    ${d.historico.length ? d.historico.map(h=>{
      const sufixoChamada = (h.chamada_tipo === 'MATRICULA' && h.chamada_numero)
        ? ` <span class="log-chamada">(${h.chamada_numero}ª chamada)</span>` : '';
      return `<div class="log-item"><div><span class="log-acao a-${h.acao}">${h.acao.replace(/_/g,' ')}</span></div><div>${h.motivo}${sufixoChamada}<div class="num" style="font-size:.72rem;color:var(--tinta-suave)">${dataBR(h.criado_em)}${autorTag(h.autor)}</div></div></div>`;
    }).join('') : '<p class="vazio">Sem histórico.</p>'}
  `);
};

// Troca o bloco de contato da ficha por um mini-formulário editável. Lê id,
// email e telefone dos data-* do próprio container (evita aspas no onclick).
window.editarContato = ()=>{
  const alvo = $('#fichaContato');
  if (!alvo) return;
  const id = alvo.dataset.id;
  const email = alvo.dataset.email || '';
  const telefone = alvo.dataset.telefone || '';
  alvo.innerHTML = `
    <div class="form-campo"><label>E-mail</label>
      <input type="email" id="edEmail" value="${email.replace(/"/g,'&quot;')}" autocomplete="off"></div>
    <div class="form-campo"><label>Telefone</label>
      <input type="text" id="edTelefone" value="${telefone.replace(/"/g,'&quot;')}" autocomplete="off"></div>
    <div class="acoes-usuario" style="margin-bottom:10px">
      <button class="btn-acao btn-ok" onclick="salvarContato(${id})">Salvar contato</button>
      <button class="btn-acao" onclick="ficha(${id})">Cancelar</button>
    </div>`;
  setTimeout(()=>{ const e = $('#edEmail'); if (e) e.focus(); }, 50);
};

window.salvarContato = async (id)=>{
  const body = form({email: $('#edEmail').value.trim(), telefone: $('#edTelefone').value.trim()});
  try {
    await api('/api/candidato/'+id+'/contato', {method:'POST', body});
    toast('Contato atualizado.');
    ficha(id);  // reabre a ficha já com os valores novos
  } catch(e){ toast(detalhe(e), true); }
};

// ---- Boot: identifica o usuário, ajusta a interface por perfil, carrega dados ----
async function boot(){
  try { EU = await api('/api/eu'); }
  catch(e){ EU = null; }
  if (EU){
    // mostra o usuário logado no topo
    const alvo = $('#usuarioAtual');
    if (alvo){
      const papel = EU.perfil === 'admin' ? 'Administrador' : 'Operador';
      alvo.textContent = `${EU.nome || EU.username} (${papel})`;
    }
    // classe no body controla a visibilidade das ações só-admin (via CSS)
    document.body.classList.toggle('perfil-admin', ehAdmin());
    document.body.classList.toggle('perfil-operador', !ehAdmin());
    // a aba Admin só aparece para admin
    const tabAdmin = document.querySelector('.tabs button[data-tab="admin"]');
    if (tabAdmin) tabAdmin.style.display = ehAdmin() ? '' : 'none';
  }
  carregarProcessos();
}
boot();
