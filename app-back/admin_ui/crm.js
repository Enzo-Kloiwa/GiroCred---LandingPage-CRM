/*!
 * GiroCred CRM — funil de pedidos, contatos, indicadores, relatórios, titulares e equipe.
 *
 * Segurança na interface:
 * - Nada de innerHTML com dados: todo texto entra por textContent (sem XSS).
 * - Toda ação que altera dados manda o token CSRF e vai por POST na mesma origem.
 * - Se a sessão cair (resposta 404 da API), a página recarrega e volta para o login.
 * - Nenhum dado vai para localStorage, sessionStorage ou console.
 */
(function () {
  'use strict';

  var doc = document;
  var BASE = doc.querySelector('meta[name="base-path"]').getAttribute('content');
  var CSRF = doc.querySelector('meta[name="csrf-token"]').getAttribute('content');
  var API = BASE + '/api';
  var NS = 'http://www.w3.org/2000/svg';

  var estado = {
    leads: [], rotulos: null, papel: null, busca: '', fichaId: null, inatividadeMin: 20,
    vista: 'funil',
    funilEtapa: '',        // '' = todas, 'andamento' ou uma etapa
    funilOrdem: 'etapa',
    focoDepois: null,      // pedido cujo botão "Mover" recebe o foco depois de redesenhar a lista
    versao: null,          // muda sempre que o quadro muda no servidor
    conhecidos: null,      // ids já vistos nesta aba (null até a primeira carga)
    novos: {},             // ids que chegaram depois que a aba abriu e ainda não foram abertos
    contatos: [], filtroPrioridade: null,
    contatoFoco: null,     // contato que recebe o foco depois de redesenhar a lista
    site: null,            // endereço público do site (link do formulário de cotação)
    indDados: null,
    relatorio: null,
    email: null
  };
  var TITULO = doc.title;

  function $(sel, ctx) { return (ctx || doc).querySelector(sel); }
  function $$(sel, ctx) { return Array.prototype.slice.call((ctx || doc).querySelectorAll(sel)); }
  function el(tag, cls, texto) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (texto !== undefined && texto !== null) e.textContent = String(texto);
    return e;
  }
  function svg(tag, attrs) {
    var e = doc.createElementNS(NS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    return e;
  }
  function limpar(no) { while (no.firstChild) no.removeChild(no.firstChild); return no; }

  /* ------------------------------------------------------------ rede */

  function sessaoEncerrada() { window.location.reload(); }

  function api(metodo, caminho, corpo) { return requisicao(API + caminho, metodo, corpo); }

  function requisicao(url, metodo, corpo) {
    var opcoes = {
      method: metodo,
      headers: { 'Accept': 'application/json' },
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error'
    };
    if (metodo !== 'GET') {
      opcoes.headers['X-CSRF-Token'] = CSRF;
      opcoes.headers['Content-Type'] = 'application/json';
      opcoes.body = JSON.stringify(corpo || {});
    }
    return fetch(url, opcoes).then(function (res) {
      if (res.status === 404) { sessaoEncerrada(); throw new Error('sessao'); }
      if (res.status === 204) return null;
      return res.json().catch(function () { return {}; }).then(function (dados) {
        if (!res.ok) {
          var erro = new Error((dados && dados.erro) || 'Não foi possível concluir. Tente de novo.');
          erro.status = res.status;
          erro.dados = dados || {};
          throw erro;
        }
        return dados;
      });
    });
  }

  function falhou(err) { if (err && err.message !== 'sessao') avisar(err.message, true); }

  /* -------------------------------------------------------- formatação */

  var moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL', maximumFractionDigits: 0 });
  var moedaCompacta = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL', notation: 'compact', maximumFractionDigits: 1 });
  var numero = new Intl.NumberFormat('pt-BR');
  var numeroCompacto = new Intl.NumberFormat('pt-BR', { notation: 'compact', maximumFractionDigits: 1 });
  var decimal1 = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  var dataHora = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
  var dataCurta = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short' });

  function fmtDataHora(iso) { return iso ? dataHora.format(new Date(iso)) : '—'; }
  function fmtData(iso) { return iso ? dataCurta.format(new Date(iso)) : '—'; }
  // "2026-12-09" (dia, sem hora) → "09/12" ou "09/12/2026"
  function fmtDia(iso, comAno) {
    var p = iso.split('-');
    return p[2] + '/' + p[1] + (comAno ? '/' + p[0] : '');
  }
  function isoDia(d) {
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function haQuanto(iso) {
    var ms = Date.now() - new Date(iso).getTime();
    var horas = Math.floor(ms / 3600000);
    if (horas < 1) return 'há menos de 1 hora';
    if (horas < 24) return 'há ' + horas + (horas === 1 ? ' hora' : ' horas');
    var dias = Math.floor(horas / 24);
    return 'há ' + dias + (dias === 1 ? ' dia' : ' dias');
  }

  function diasAte(iso) { return Math.ceil((new Date(iso).getTime() - Date.now()) / 86400000); }

  function rotulo(grupo, chave) {
    return (estado.rotulos && estado.rotulos[grupo] && estado.rotulos[grupo][chave]) || chave || '—';
  }
  function rotuloMotivo(status, motivo) {
    if (!motivo) return '';
    return status === 'desistiu' ? rotulo('motivos_desistencia', motivo) : rotulo('motivos', motivo);
  }
  function plural(n, um, varios) { return numero.format(n) + ' ' + (n === 1 ? um : varios); }

  /* ---------------------------------------------------- filtro de datas */

  // Os filtros de data do CRM vão até 2 anos para trás (o servidor confere a mesma regra).
  var DIAS_ATRAS = 730;
  function hojeIso() { return isoDia(new Date()); }
  function somarDias(iso, n) {
    var p = iso.split('-');
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    d.setDate(d.getDate() + n);
    return isoDia(d);
  }
  function limiteAntigo() { return somarDias(hojeIso(), -DIAS_ATRAS); }
  function diaDe(iso) { return iso ? isoDia(new Date(iso)) : ''; }
  function limitarCampoData(campo) {
    campo.min = limiteAntigo();
    campo.max = hojeIso();
  }

  var ATALHOS_LISTA = [['hoje', 'Hoje'], ['7', 'Últimos 7 dias'], ['30', 'Últimos 30 dias'], ['90', 'Últimos 90 dias'],
    ['365', 'Últimos 12 meses']];

  /**
   * Seletor de período: atalhos e, em "Entre datas", dois campos de data.
   * opcoes: nome, rotulo, qualquer (texto da opção sem filtro, ou null), padrao, atalhos, aoMudar(periodo).
   * periodo() devolve null (sem filtro), {erro} ou {de, ate} em AAAA-MM-DD.
   */
  function criarFiltroDatas(raiz, opcoes) {
    var id = 'fd-' + opcoes.nome;
    limpar(raiz);
    var rotuloEl = el('label', 'filtro-datas-rotulo', opcoes.rotulo);
    rotuloEl.htmlFor = id;
    var sel = el('select', 'select select-sm');
    sel.id = id;
    var itens = [];
    if (opcoes.qualquer) itens.push(['', opcoes.qualquer]);
    itens = itens.concat(opcoes.atalhos || ATALHOS_LISTA).concat([['datas', 'Entre datas']]);
    itens.forEach(function (it) {
      var o = el('option', null, it[1]);
      o.value = it[0];
      sel.appendChild(o);
    });
    sel.value = opcoes.padrao || '';
    var campos = el('span', 'filtro-datas-campos');
    campos.hidden = true;
    function campoData(sufixo, nome) {
      var rot = el('label', 'visually-hidden', nome);
      rot.htmlFor = id + '-' + sufixo;
      var c = el('input', 'input input-sm');
      c.type = 'date';
      c.id = id + '-' + sufixo;
      limitarCampoData(c);
      campos.appendChild(rot);
      campos.appendChild(c);
      return c;
    }
    var de = campoData('de', 'Data inicial');
    campos.appendChild(el('span', 'filtro-datas-ate', 'até'));
    var ate = campoData('ate', 'Data final');
    var erro = el('span', 'filtro-datas-erro');
    erro.setAttribute('role', 'alert');
    erro.hidden = true;
    raiz.appendChild(rotuloEl);
    raiz.appendChild(sel);
    raiz.appendChild(campos);
    raiz.appendChild(erro);

    function periodo() {
      var v = sel.value;
      if (!v) return null;
      var hoje = hojeIso();
      if (v === 'hoje') return { de: hoje, ate: hoje };
      if (v === 'datas') {
        var a = de.value || limiteAntigo(), b = ate.value || hoje;
        if (a > b) return { erro: 'A data inicial precisa vir antes da final.' };
        if (a < limiteAntigo()) return { erro: 'Escolha datas dos últimos 2 anos.' };
        if (b > hoje) return { erro: 'A data final não pode ser depois de hoje.' };
        return { de: a, ate: b };
      }
      return { de: somarDias(hoje, -(Number(v) - 1)), ate: hoje, dias: Number(v) };
    }
    function mudou() {
      campos.hidden = sel.value !== 'datas';
      var p = periodo();
      var problema = p && p.erro;
      erro.hidden = !problema;
      erro.textContent = problema || '';
      [de, ate].forEach(function (c) {
        if (problema) c.setAttribute('aria-invalid', 'true'); else c.removeAttribute('aria-invalid');
      });
      if (!problema) opcoes.aoMudar(p);
    }
    sel.addEventListener('change', function () {
      if (sel.value === 'datas' && !de.value && !ate.value) {
        de.value = somarDias(hojeIso(), -29);
        ate.value = hojeIso();
      }
      mudou();
    });
    de.addEventListener('change', mudou);
    ate.addEventListener('change', mudou);
    return {
      periodo: periodo,
      // Data e hora (ISO) dentro do período escolhido? Sem filtro, tudo entra.
      contem: function (iso) {
        var p = periodo();
        if (!p || p.erro) return true;
        var d = diaDe(iso);
        return d >= p.de && d <= p.ate;
      },
      consulta: function () {
        var p = periodo();
        if (!p || p.erro) return '';
        return 'de=' + encodeURIComponent(p.de) + '&ate=' + encodeURIComponent(p.ate);
      },
      ativo: function () { var p = periodo(); return !!(p && !p.erro); }
    };
  }

  // Monta e baixa um CSV (separador ";" e BOM para o Excel abrir com acentos).
  function salvarCsv(nomeArquivo, linhas) {
    function celula(v) {
      var s = v === null || v === undefined ? '' : String(v);
      // Evita que o Excel trate o texto como fórmula (injeção de CSV).
      if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
      return /[";\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    }
    var texto = linhas.map(function (l) { return l.map(celula).join(';'); }).join('\r\n');
    var blob = new Blob(['\ufeff' + texto], { type: 'text/csv;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = el('a');
    a.href = url;
    a.download = nomeArquivo;
    doc.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }

  /* ------------------------------------------------------------- avisos */

  // Com uma janela modal aberta, o resto da página fica inerte; por isso cada janela tem o seu aviso.
  var toastTimer = null;
  function avisar(msg, erro) {
    var abertos = $$('dialog[open]');
    var alvo = abertos.length ? $('[data-toast]', abertos[abertos.length - 1]) : $('body > [data-toast]');
    $$('[data-toast]').forEach(function (t) { if (t !== alvo) { t.textContent = ''; t.classList.remove('is-visivel'); } });
    alvo.textContent = msg;
    alvo.classList.toggle('is-erro', !!erro);
    alvo.classList.add('is-visivel');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { alvo.classList.remove('is-visivel'); alvo.textContent = ''; }, 4500);
  }

  /* --------------------------------------------------- confirmação genérica */

  var modalConf = $('[data-confirmar-modal]');
  var confResolver = null;
  function confirmar(titulo, texto, botao) {
    $('[data-conf-titulo]', modalConf).textContent = titulo;
    $('[data-conf-texto]', modalConf).textContent = texto;
    $('[data-conf-ok]', modalConf).textContent = botao;
    modalConf.showModal();
    $('[data-conf-cancelar]', modalConf).focus();
    return new Promise(function (resolve) { confResolver = resolve; });
  }
  $('[data-confirmar-form]').addEventListener('submit', function (e) {
    e.preventDefault();
    modalConf.close();
    if (confResolver) { confResolver(true); confResolver = null; }
  });
  $('[data-conf-cancelar]').addEventListener('click', function () { modalConf.close(); });
  modalConf.addEventListener('close', function () { if (confResolver) { confResolver(false); confResolver = null; } });

  /* ============================================================== FUNIL */

  // Lista de pedidos (antes era um quadro de colunas): filtros por etapa e data, ordem e
  // um menu "Mover" em cada linha. Clicar no nome (ou na linha) abre a ficha.
  var ORDEM_ETAPAS = ['esperando', 'em_analise', 'aprovado', 'contratado', 'negado', 'desistiu'];
  var funilLinhas = $('[data-funil-linhas]');
  var funilWrap = $('[data-funil-wrap]');
  var funilEtapas = $('[data-funil-etapas]');
  var funilOrdem = $('[data-funil-ordem]');
  var resumo = $('[data-resumo]');
  var menuMover = $('[data-menu-mover]');
  var menuDe = null;
  var chipsEtapa = {};

  var filtroFunil = criarFiltroDatas($('[data-filtro-datas="funil"]'), {
    nome: 'funil', rotulo: 'Recebidos', qualquer: 'Em qualquer data', aoMudar: function () { renderizarQuadro(); }
  });

  function visiveis(lista) {
    var termo = estado.busca;
    if (!termo) return lista;
    return lista.filter(function (l) {
      // Contato cadastrado à mão não tem protocolo.
      return l.nome.toLowerCase().indexOf(termo) !== -1 || (l.protocolo || '').toLowerCase().indexOf(termo) !== -1;
    });
  }

  function ordenar(lista) {
    var pos = {};
    ORDEM_ETAPAS.forEach(function (s, i) { pos[s] = i; });
    function t(iso) { return new Date(iso).getTime(); }
    var modo = estado.funilOrdem;
    return lista.slice().sort(function (a, b) {
      if (modo === 'recentes') return t(b.criado_em) - t(a.criado_em);
      if (modo === 'antigos') return t(a.criado_em) - t(b.criado_em);
      if (modo === 'parados') return t(a.status_desde) - t(b.status_desde);
      if (modo === 'valor') return (b.valor - a.valor) || (t(b.criado_em) - t(a.criado_em));
      return ((pos[a.status] || 0) - (pos[b.status] || 0)) || (t(a.status_desde) - t(b.status_desde));
    });
  }

  // Botões de etapa: criados uma vez e só atualizados (o foco não se perde ao filtrar).
  function atualizarChips(base) {
    var andamento = estado.rotulos.em_andamento;
    var contagem = { '': base.length, andamento: 0 };
    base.forEach(function (l) {
      contagem[l.status] = (contagem[l.status] || 0) + 1;
      if (andamento.indexOf(l.status) !== -1) contagem.andamento += 1;
    });
    var opcoes = [['', 'Todas'], ['andamento', 'Em andamento']].concat(ORDEM_ETAPAS.map(function (s) { return [s, rotulo('status', s)]; }));
    opcoes.forEach(function (o) {
      var chip = chipsEtapa[o[0]];
      if (!chip) {
        chip = el('button', 'filtro filtro-etapa');
        chip.type = 'button';
        if (ORDEM_ETAPAS.indexOf(o[0]) !== -1) {
          var ponto = el('span', 'etapa-ponto');
          ponto.setAttribute('data-status', o[0]);
          chip.appendChild(ponto);
        }
        chip.appendChild(el('span', 'filtro-nome', o[1]));
        chip.appendChild(el('span', 'filtro-n'));
        chip.addEventListener('click', function () {
          estado.funilEtapa = o[0];
          renderizarQuadro();
        });
        chipsEtapa[o[0]] = chip;
        funilEtapas.appendChild(chip);
      }
      $('.filtro-n', chip).textContent = numero.format(contagem[o[0]] || 0);
      chip.setAttribute('aria-pressed', String(estado.funilEtapa === o[0]));
    });
  }

  // A lista aparece em lotes (150 por vez): com centenas de pedidos, desenhar tudo de uma vez deixa a tela lenta.
  // O próximo lote entra sozinho quando a rolagem chega perto do fim, ou pelo botão "Mostrar mais".
  var LOTE = 150;
  var funil = { lista: [], mostrados: 0, grupo: null, contagem: {}, agrupar: false, chave: '' };
  var observadorMais = window.IntersectionObserver ? new IntersectionObserver(function (itens) {
    itens.forEach(function (it) { if (it.isIntersecting) mostrarMais(false); });
  }, { root: funilWrap, rootMargin: '0px 0px 300px 0px' }) : null;

  function renderizarQuadro() {
    if (!estado.rotulos) return;
    var andamento = estado.rotulos.em_andamento;
    var base = visiveis(estado.leads).filter(function (l) { return filtroFunil.contem(l.criado_em); });
    atualizarChips(base);
    var lista = ordenar(base.filter(function (l) {
      if (!estado.funilEtapa) return true;
      if (estado.funilEtapa === 'andamento') return andamento.indexOf(l.status) !== -1;
      return l.status === estado.funilEtapa;
    }));

    if (menuMover.matches && menuMover.matches(':popover-open')) menuMover.hidePopover();
    // Mudou o filtro ou a ordem: volta ao primeiro lote. Só os dados mudaram: mantém o que já estava aberto.
    var p = filtroFunil.periodo();
    var chave = [estado.funilEtapa, estado.funilOrdem, estado.busca, p && !p.erro ? p.de + p.ate : ''].join('|');
    var mesmoFiltro = chave === funil.chave;
    var quantos = mesmoFiltro ? Math.max(LOTE, funil.mostrados) : LOTE;
    funil.chave = chave;
    funil.lista = lista;
    funil.mostrados = 0;
    funil.grupo = null;
    funil.agrupar = estado.funilOrdem === 'etapa' && ORDEM_ETAPAS.indexOf(estado.funilEtapa) === -1;
    funil.contagem = {};
    lista.forEach(function (l) { funil.contagem[l.status] = (funil.contagem[l.status] || 0) + 1; });

    limpar(funilLinhas);
    if (!lista.length) {
      var tr = el('tr');
      var filtrando = estado.busca || estado.funilEtapa || filtroFunil.ativo();
      var td = el('td', 'tabela-vazia', filtrando ? 'Nenhum pedido com esses filtros.'
        : 'Nenhum pedido ainda. Eles aparecem aqui assim que chegam pelo site.');
      td.colSpan = 7;
      tr.appendChild(td);
      funilLinhas.appendChild(tr);
    }
    if (!mesmoFiltro) funilWrap.scrollTop = 0;          // lista nova começa do topo
    acrescentarLinhas(quantos);

    var emAndamento = estado.leads.filter(function (l) { return andamento.indexOf(l.status) !== -1; }).length;
    var expirando = estado.leads.filter(function (l) {
      return andamento.indexOf(l.status) !== -1 && diasAte(l.retencao_ate) <= 7;
    }).length;
    var partes = [plural(estado.leads.length, 'pedido', 'pedidos') + ' no funil, ' + numero.format(emAndamento) + ' em andamento'];
    if (lista.length !== estado.leads.length) partes.push(plural(lista.length, 'aparece', 'aparecem') + ' com os filtros');
    if (expirando) partes.push(plural(expirando, 'pedido', 'pedidos') + ' com dados vencendo em até 7 dias');
    resumo.textContent = partes.join('. ') + '.';
    aplicarFocoDepois();
  }

  // Põe na tabela os próximos n pedidos da lista filtrada (com o título da etapa quando ela muda).
  function acrescentarLinhas(n) {
    var antigo = $('.linha-mais', funilLinhas);
    if (antigo) {
      if (observadorMais) observadorMais.unobserve(antigo);
      antigo.remove();
    }
    var pedaco = doc.createDocumentFragment();          // monta fora da página e insere de uma vez
    var fim = Math.min(funil.lista.length, funil.mostrados + n);
    var primeira = null;
    for (var i = funil.mostrados; i < fim; i++) {
      var l = funil.lista[i];
      if (funil.agrupar && l.status !== funil.grupo) {
        funil.grupo = l.status;
        var trG = el('tr', 'linha-grupo');
        var th = el('th');
        th.scope = 'colgroup';
        th.colSpan = 7;
        var ponto = el('span', 'etapa-ponto');
        ponto.setAttribute('data-status', l.status);
        th.appendChild(ponto);
        th.appendChild(doc.createTextNode(rotulo('status', l.status) + ' '));
        th.appendChild(el('span', 'linha-grupo-n', plural(funil.contagem[l.status], 'pedido', 'pedidos')));
        trG.appendChild(th);
        pedaco.appendChild(trG);
      }
      var linha = linhaPedido(l);
      if (!primeira) primeira = linha;
      pedaco.appendChild(linha);
    }
    funil.mostrados = fim;
    if (funil.mostrados < funil.lista.length) {
      var falta = funil.lista.length - funil.mostrados;
      var trM = el('tr', 'linha-mais');
      var td = el('td');
      td.colSpan = 7;
      var botao = el('button', 'btn btn-ghost btn-sm', 'Mostrar mais ' + numero.format(Math.min(LOTE, falta)));
      botao.type = 'button';
      botao.setAttribute('data-mostrar-mais', '');
      td.appendChild(botao);
      td.appendChild(el('span', 'linha-mais-texto', 'Mostrando ' + numero.format(funil.mostrados) + ' de ' + numero.format(funil.lista.length) + ' pedidos. Os outros aparecem ao rolar a lista.'));
      trM.appendChild(td);
      pedaco.appendChild(trM);
      if (observadorMais) observadorMais.observe(trM);
    }
    funilLinhas.appendChild(pedaco);
    return primeira;
  }

  function mostrarMais(peloBotao) {
    if (funil.mostrados >= funil.lista.length) return;
    var primeira = acrescentarLinhas(LOTE);
    // Pelo teclado, o foco vai para o primeiro pedido que acabou de aparecer.
    if (peloBotao && primeira) $('.linha-nome', primeira).focus();
  }

  function linhaPedido(l) {
    var tr = el('tr', 'funil-linha');
    tr.setAttribute('data-id', l.id);
    var novo = !!estado.novos[l.id];
    if (novo) tr.classList.add('is-novo');

    var tdC = el('td', 'funil-cliente');
    var nome = el('button', 'linha-nome', l.nome);
    nome.type = 'button';
    nome.setAttribute('data-abrir', l.id);
    tdC.appendChild(nome);
    var sub = el('span', 'linha-sub');
    sub.appendChild(el('code', 'codigo-curto', l.protocolo));
    if (novo) sub.appendChild(el('span', 'selo selo-novo', 'Novo'));
    tdC.appendChild(sub);
    tr.appendChild(tdC);

    var tdE = el('td', 'funil-etapa');
    var pill = el('span', 'status-pill', rotulo('status', l.status));
    pill.setAttribute('data-status', l.status);
    tdE.appendChild(pill);
    tdE.appendChild(el('span', 'linha-sub', 'Nesta etapa ' + haQuanto(l.status_desde)));
    tr.appendChild(tdE);

    var tdV = el('td', 'num');
    tdV.appendChild(el('span', 'linha-valor', moeda.format(l.valor)));
    tdV.appendChild(el('span', 'linha-sub', 'em ' + l.parcelas + ' parcelas'));
    tr.appendChild(tdV);

    var tdP = el('td', 'funil-perfil');
    tdP.appendChild(el('span', null, rotulo('faixas', l.faixa_renda)));
    tdP.appendChild(el('span', 'linha-sub', rotulo('ocupacoes', l.ocupacao)));
    tr.appendChild(tdP);

    var tdR = el('td', 'funil-recebido');
    tdR.appendChild(el('span', null, fmtDataHora(l.criado_em)));
    tdR.appendChild(el('span', 'linha-sub', haQuanto(l.criado_em)));
    tr.appendChild(tdR);

    var tdA = el('td', 'linha-avisos');
    if (l.repetido) tdA.appendChild(el('span', 'selo selo-repetido', 'CPF repetido'));
    if (l.marketing_optin) tdA.appendChild(el('span', 'selo selo-ofertas', 'Aceita ofertas'));
    if (l.parceiro) tdA.appendChild(el('span', 'selo selo-parceiro', 'Indicação: ' + l.parceiro));
    var dias = diasAte(l.retencao_ate);
    if (dias <= 7 && estado.rotulos.em_andamento.indexOf(l.status) !== -1) {
      tdA.appendChild(el('span', 'selo selo-expira', dias <= 0 ? 'Dados vencidos' : 'Dados vencem em ' + dias + 'd'));
    }
    if (!tdA.firstChild) tdA.appendChild(el('span', 'linha-nada', '—'));
    tr.appendChild(tdA);

    var tdX = el('td', 'linha-acoes');
    var mover = el('button', 'btn btn-ghost btn-sm btn-mover', 'Mover');
    mover.type = 'button';
    mover.setAttribute('aria-haspopup', 'true');
    mover.setAttribute('aria-expanded', 'false');
    mover.setAttribute('aria-controls', 'menu-mover');
    mover.setAttribute('aria-label', 'Mover o pedido de ' + l.nome + ' para outra etapa');
    mover.setAttribute('data-mover-linha', l.id);
    tdX.appendChild(mover);
    tr.appendChild(tdX);
    return tr;
  }

  // Um só ouvinte para a lista toda (mais leve com centenas de pedidos): nome, "Mover" e a linha.
  funilLinhas.addEventListener('click', function (e) {
    if (e.target.closest('[data-mostrar-mais]')) { mostrarMais(true); return; }
    var botaoMover = e.target.closest('[data-mover-linha]');
    if (botaoMover) {
      var id = botaoMover.getAttribute('data-mover-linha');
      var lead = estado.leads.filter(function (x) { return x.id === id; })[0];
      if (lead) abrirMenuMover(botaoMover, lead);
      return;
    }
    var nome = e.target.closest('[data-abrir]');
    if (nome) { abrirFicha(nome.getAttribute('data-abrir')); return; }
    if (e.target.closest('button, a, input, select')) return;
    var linha = e.target.closest('tr[data-id]');
    if (linha) abrirFicha(linha.getAttribute('data-id'));    // clicar em qualquer parte da linha também abre a ficha
  });

  /* ------------------------------------------------------- menu "Mover" */

  function fecharMenuMover() {
    if (menuMover.matches && menuMover.matches(':popover-open')) menuMover.hidePopover();
  }

  function posicionarMenu(ancora) {
    var r = ancora.getBoundingClientRect();
    var w = menuMover.offsetWidth, h = menuMover.offsetHeight;
    var esquerda = Math.min(Math.max(8, r.right - w), window.innerWidth - w - 8);
    var topo = r.bottom + 6;
    if (topo + h > window.innerHeight - 8) topo = Math.max(8, r.top - h - 6);
    menuMover.style.setProperty('left', esquerda + 'px');
    menuMover.style.setProperty('top', topo + 'px');
  }

  function abrirMenuMover(botao, l) {
    if (!menuMover.showPopover) { abrirFicha(l.id); return; }       // navegador antigo: usa a ficha
    var mesmo = menuDe === botao && menuMover.matches(':popover-open');
    fecharMenuMover();
    if (mesmo) return;
    menuDe = botao;
    limpar(menuMover);
    menuMover.setAttribute('aria-label', 'Mover o pedido ' + l.protocolo);
    menuMover.appendChild(el('p', 'menu-titulo', 'Mover ' + l.protocolo + ' para'));
    var lista = el('ul', 'menu-lista');
    (estado.rotulos.transicoes[l.status] || []).forEach(function (s) {
      var li = el('li');
      var b = el('button', 'menu-item');
      b.type = 'button';
      var ponto = el('span', 'etapa-ponto');
      ponto.setAttribute('data-status', s);
      b.appendChild(ponto);
      b.appendChild(doc.createTextNode(rotulo('status', s)));
      b.addEventListener('click', function () {
        estado.focoDepois = l.id;
        fecharMenuMover();
        pedirMudanca(l.id, s);
      });
      li.appendChild(b);
      lista.appendChild(li);
    });
    menuMover.appendChild(lista);
    var ficha = el('button', 'menu-item menu-item-ficha', 'Abrir a ficha');
    ficha.type = 'button';
    ficha.addEventListener('click', function () { fecharMenuMover(); abrirFicha(l.id); });
    menuMover.appendChild(ficha);
    menuMover.showPopover();
    posicionarMenu(botao);
    botao.setAttribute('aria-expanded', 'true');
    var primeiro = $('.menu-item', menuMover);
    if (primeiro) primeiro.focus();
  }

  menuMover.addEventListener('toggle', function (e) {
    if (e.newState !== 'closed' || !menuDe) return;
    var de = menuDe;
    menuDe = null;
    de.setAttribute('aria-expanded', 'false');
    var foco = doc.activeElement;
    if ((!foco || foco === doc.body || menuMover.contains(foco)) && de.isConnected) de.focus();
  });
  // Setas para cima e para baixo andam pelas opções do menu.
  menuMover.addEventListener('keydown', function (e) {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return;
    var itens = $$('.menu-item', menuMover);
    var i = itens.indexOf(doc.activeElement);
    e.preventDefault();
    if (e.key === 'Home') i = 0;
    else if (e.key === 'End') i = itens.length - 1;
    else i = (i + (e.key === 'ArrowDown' ? 1 : -1) + itens.length) % itens.length;
    itens[i].focus();
  });
  // Ao rolar a lista ou a página, o menu acompanha o botão; some só se o botão sair da área visível.
  function acompanharMenu() {
    if (!menuDe || !(menuMover.matches && menuMover.matches(':popover-open'))) return;
    var r = menuDe.getBoundingClientRect(), caixa = funilWrap.getBoundingClientRect();
    var visivel = r.bottom > caixa.top && r.top < caixa.bottom && r.right > caixa.left && r.left < caixa.right &&
      r.bottom > 0 && r.top < window.innerHeight;
    if (visivel) posicionarMenu(menuDe); else fecharMenuMover();
  }
  funilWrap.addEventListener('scroll', acompanharMenu, { passive: true });
  window.addEventListener('scroll', acompanharMenu, { passive: true });
  window.addEventListener('resize', acompanharMenu);

  // Depois de mudar a etapa, o foco volta para o botão "Mover" da mesma linha (se ela ainda aparece).
  function aplicarFocoDepois() {
    if (!estado.focoDepois || $$('dialog[open]').length) return;
    var id = estado.focoDepois;
    estado.focoDepois = null;
    var foco = doc.activeElement;
    if (foco && foco !== doc.body && foco.isConnected) return;
    var alvo = $('[data-mover-linha="' + id + '"]', funilLinhas);
    (alvo || funilWrap).focus();
  }

  funilOrdem.addEventListener('change', function () {
    estado.funilOrdem = funilOrdem.value;
    renderizarQuadro();
  });

  function carregarLeads() {
    return api('GET', '/leads').then(function (dados) {
      var chegaram = [];
      if (estado.conhecidos) {
        dados.leads.forEach(function (l) { if (!estado.conhecidos[l.id]) chegaram.push(l); });
      }
      estado.conhecidos = {};
      dados.leads.forEach(function (l) { estado.conhecidos[l.id] = true; });
      chegaram.forEach(function (l) { estado.novos[l.id] = true; });
      Object.keys(estado.novos).forEach(function (id) { if (!estado.conhecidos[id]) delete estado.novos[id]; });
      estado.leads = dados.leads;
      estado.versao = dados.versao || null;
      renderizarQuadro();
      marcarNovos();
      if (chegaram.length === 1) avisar('Pedido novo: ' + chegaram[0].nome + ' (' + chegaram[0].protocolo + ').');
      else if (chegaram.length > 1) avisar(chegaram.length + ' pedidos novos na etapa ' + rotulo('status', chegaram[0].status) + '.');
    });
  }

  // Contador de pedidos novos no título da aba e no ícone do aplicativo instalado.
  function marcarNovos() {
    var n = Object.keys(estado.novos).length;
    doc.title = n ? '(' + n + ') ' + TITULO : TITULO;
    try {
      if (n && navigator.setAppBadge) navigator.setAppBadge(n).catch(function () {});
      else if (!n && navigator.clearAppBadge) navigator.clearAppBadge().catch(function () {});
    } catch (e) { /* navegador sem suporte */ }
  }

  function marcarVisto(id) {
    if (!estado.novos[id]) return;
    delete estado.novos[id];
    var linha = $('tr[data-id="' + id + '"]', funilLinhas);
    if (linha) {
      linha.classList.remove('is-novo');
      var selo = $('.selo-novo', linha);
      if (selo) selo.remove();
    }
    marcarNovos();
  }

  // Pergunta ao servidor, a cada 15 s, só SE o funil mudou (resposta sem dado pessoal).
  // A lista completa só é baixada quando há novidade, e nunca com uma janela aberta.
  var checando = false;
  function verificarNovidades() {
    if (checando || doc.hidden || !estado.rotulos) return;
    if ($$('dialog[open]').length || estado.vista !== 'funil') return;
    if (menuMover.matches && menuMover.matches(':popover-open')) return;
    checando = true;
    requisicao(API + '/leads/versao', 'GET').then(function (v) {
      if (v && v.versao !== estado.versao) return carregarLeads();
    }).catch(function () {}).then(function () { checando = false; });
  }

  /* -------------------------------------------------------- mudar status */

  function pedirMudanca(id, status) {
    if (status === 'negado' || status === 'desistiu') { abrirEncerramento(id, status); return; }
    mudarStatus(id, { status: status }).catch(function () {});
  }

  function mudarStatus(id, corpo) {
    return api('POST', '/leads/' + encodeURIComponent(id) + '/status', corpo).then(function (det) {
      marcarVisto(id);
      atualizarLocal(det);
      avisar('Pedido ' + det.protocolo + ' movido para ' + rotulo('status', det.status) + '.');
      if (estado.fichaId === id) preencherFicha(det);
      return det;
    }).catch(function (err) { falhou(err); throw err; });
  }

  function atualizarLocal(det) {
    estado.leads.forEach(function (l) {
      if (l.id === det.id) { l.status = det.status; l.status_desde = det.status_desde; l.retencao_ate = det.retencao_ate; }
    });
    renderizarQuadro();
  }

  /* ------------------------------------------- encerramento (negar/desistir) */

  var modalEnc = $('[data-encerrar]');
  var formEnc = $('[data-encerrar-form]');
  var selMotivo = $('[data-enc-motivo]');
  var obsEnc = $('[data-enc-obs]');
  var erroEnc = $('[data-enc-erro]');
  var encerrar = { id: null, status: null };

  var TEXTOS_ENCERRAMENTO = {
    negado: {
      titulo: 'Negar pedido',
      texto: 'O motivo fica registrado e ajuda a responder se o cliente pedir revisão (LGPD, art. 20). Nunca negue por idade, sexo, raça, religião, deficiência, origem ou orientação sexual.',
      botao: 'Confirmar negativa', falta: 'Escolha o motivo da negativa.', grupo: 'motivos'
    },
    desistiu: {
      titulo: 'Registrar desistência',
      texto: 'Anote por que o cliente desistiu. Esses motivos aparecem nos relatórios e mostram onde o funil perde clientes.',
      botao: 'Confirmar desistência', falta: 'Escolha o motivo da desistência.', grupo: 'motivos_desistencia'
    }
  };

  function abrirEncerramento(id, status) {
    var t = TEXTOS_ENCERRAMENTO[status];
    encerrar = { id: id, status: status };
    $('[data-enc-titulo]').textContent = t.titulo;
    $('[data-enc-texto]').textContent = t.texto;
    $('[data-enc-confirmar]').textContent = t.botao;
    limpar(selMotivo);
    var vazio = el('option', null, 'Selecione');
    vazio.value = '';
    selMotivo.appendChild(vazio);
    var motivos = estado.rotulos[t.grupo];
    Object.keys(motivos).forEach(function (k) {
      if (k === 'arrependimento') {
        var lead = estado.leads.filter(function (l) { return l.id === id; })[0];
        if (!lead || lead.status !== 'contratado') return;     // arrependimento só depois de contratar
      }
      var o = el('option', null, motivos[k]);
      o.value = k;
      selMotivo.appendChild(o);
    });
    obsEnc.value = '';
    erroEnc.hidden = true;
    modalEnc.showModal();
    selMotivo.focus();
  }

  formEnc.addEventListener('submit', function (e) {
    e.preventDefault();
    var motivo = selMotivo.value;
    var obs = obsEnc.value.trim();
    var t = TEXTOS_ENCERRAMENTO[encerrar.status];
    if (!motivo) { erroEnc.textContent = t.falta; erroEnc.hidden = false; selMotivo.focus(); return; }
    if (motivo === 'outro' && !obs) { erroEnc.textContent = 'Descreva o motivo na observação.'; erroEnc.hidden = false; obsEnc.focus(); return; }
    var corpo = { status: encerrar.status, motivo: motivo };
    if (obs) corpo.observacao = obs;
    mudarStatus(encerrar.id, corpo).then(function () { modalEnc.close(); }).catch(function () {});
  });
  $('[data-enc-cancelar]').addEventListener('click', function () { modalEnc.close(); });
  modalEnc.addEventListener('close', function () { setTimeout(aplicarFocoDepois, 0); });

  /* ------------------------------------------------------------- ficha */

  var ficha = $('[data-ficha]');
  var cpfTimer = null;

  function campo(nome) { return $('[data-f="' + nome + '"]', ficha); }

  function abrirFicha(id) {
    api('GET', '/leads/' + encodeURIComponent(id)).then(function (det) {
      marcarVisto(id);
      estado.fichaId = id;
      preencherFicha(det);
      if (!ficha.open) ficha.showModal();
      $('[data-fechar]', ficha).focus();
    }).catch(falhou);
  }

  function preencherFicha(d) {
    campo('protocolo').textContent = 'Protocolo ' + d.protocolo;
    campo('nome').textContent = d.nome || '—';
    var pill = campo('status');
    pill.textContent = rotulo('status', d.status) + (d.motivo ? ': ' + rotuloMotivo(d.status, d.motivo) : '');
    pill.setAttribute('data-status', d.status);

    campo('valor').textContent = moeda.format(d.valor);
    campo('parcelas').textContent = d.parcelas + ' parcelas mensais';
    campo('faixa_renda').textContent = rotulo('faixas', d.faixa_renda);
    campo('ocupacao').textContent = rotulo('ocupacoes', d.ocupacao);
    campo('criado_em').textContent = fmtDataHora(d.criado_em);
    campo('retencao_ate').textContent = fmtData(d.retencao_ate);
    $('[data-par-ficha]', ficha).hidden = !d.parceiro;
    campo('parceiro').textContent = d.parceiro ? d.parceiro.nome + (d.parceiro.ativo ? '' : ' (parceiro desativado)') : '';

    clearTimeout(cpfTimer);
    campo('cpf').textContent = d.cpf_mascarado || '—';
    $('[data-revelar]', ficha).hidden = false;
    campo('nascimento').textContent = d.nascimento ? d.nascimento + ' (' + d.idade + ' anos)' : '—';
    campo('celular').textContent = d.celular || '—';
    campo('email').textContent = d.email || '—';

    campo('autorizacao_scr_em').textContent = d.autorizacao_scr_em ? 'Autorizada em ' + fmtDataHora(d.autorizacao_scr_em) : 'Não autorizada';
    campo('scr_consultado_em').textContent = d.scr_consultado_em ? fmtDataHora(d.scr_consultado_em) : 'Ainda não';
    campo('declaracao_titular_em').textContent = d.declaracao_titular_em ? 'Confirmada em ' + fmtDataHora(d.declaracao_titular_em) : '—';
    campo('marketing_optin').textContent = d.marketing_optin ? 'Sim, pediu para receber' : 'Não';
    campo('versao_textos').textContent = d.versao_textos;

    // Só os caminhos permitidos a partir da etapa atual.
    var mover = limpar($('[data-mover]', ficha));
    (estado.rotulos.transicoes[d.status] || []).forEach(function (s) {
      var b = el('button', 'btn btn-ghost btn-sm', rotulo('status', s));
      b.type = 'button';
      b.setAttribute('data-para', s);
      b.addEventListener('click', function () { pedirMudanca(d.id, s); });
      mover.appendChild(b);
    });

    var hist = limpar($('[data-historico]', ficha));
    d.historico.slice().reverse().forEach(function (h) {
      var li = el('li');
      var texto = h.de ? rotulo('status', h.de) + ' para ' + rotulo('status', h.para) : 'Pedido recebido em ' + rotulo('status', h.para);
      if (h.motivo) texto += ' (' + rotuloMotivo(h.para, h.motivo) + ')';
      li.appendChild(el('span', null, texto));
      li.appendChild(el('span', 'hist-quando', fmtDataHora(h.em) + ' por ' + (h.por || '—')));
      hist.appendChild(li);
    });

    var notas = limpar($('[data-notas]', ficha));
    if (!d.notas.length) notas.appendChild(el('li', null, 'Nenhuma nota ainda.'));
    d.notas.slice().reverse().forEach(function (n) {
      var li = el('li');
      li.appendChild(el('span', null, n.texto));
      li.appendChild(el('span', 'nota-meta', fmtDataHora(n.em) + ' por ' + (n.por || '—')));
      notas.appendChild(li);
    });

    $('[data-aviso-idoso]', ficha).hidden = !d.publico_protegido;
    var blocoUf = $('[data-regras-uf]', ficha);
    var listaUf = limpar($('[data-regras-uf-lista]', ficha));
    blocoUf.hidden = !(d.regras_estaduais && d.regras_estaduais.length);
    if (!blocoUf.hidden) {
      $('[data-regras-uf-titulo]', ficha).textContent = 'O DDD do celular indica ' + d.uf_nome +
        '. Confirme onde a pessoa mora antes de aplicar:';
      d.regras_estaduais.forEach(function (r) {
        var li = el('li');
        li.appendChild(el('strong', null, r.norma + ': '));
        li.appendChild(doc.createTextNode(r.regra));
        listaUf.appendChild(li);
      });
    }
    $('[data-so-admin]', ficha).hidden = estado.papel !== 'admin';
    ficha.setAttribute('data-id', d.id);
    ficha.setAttribute('data-protocolo', d.protocolo);
  }

  $('[data-fechar]', ficha).addEventListener('click', function () { ficha.close(); });
  ficha.addEventListener('close', function () {
    estado.fichaId = null;
    clearTimeout(cpfTimer);
    campo('cpf').textContent = '';
    if (estado.vista === 'contatos') carregarContatos();
  });
  ficha.addEventListener('click', function (e) { if (e.target === ficha) ficha.close(); });

  $('[data-revelar]', ficha).addEventListener('click', function () {
    var id = ficha.getAttribute('data-id');
    var botao = this;
    api('POST', '/leads/' + encodeURIComponent(id) + '/revelar-cpf').then(function (r) {
      campo('cpf').textContent = r.cpf;
      botao.hidden = true;
      cpfTimer = setTimeout(function () {
        api('GET', '/leads/' + encodeURIComponent(id)).then(preencherFicha).catch(function () {});
      }, 30000);
      avisar('CPF visível por 30 segundos. A consulta foi registrada na auditoria.');
    }).catch(falhou);
  });

  $('[data-scr]', ficha).addEventListener('click', function () {
    var id = ficha.getAttribute('data-id');
    api('POST', '/leads/' + encodeURIComponent(id) + '/scr-consultado').then(function (det) {
      preencherFicha(det);
      avisar('Consulta ao SCR registrada. A autorização será guardada por 5 anos.');
    }).catch(falhou);
  });

  $('[data-nota-form]', ficha).addEventListener('submit', function (e) {
    e.preventDefault();
    var campoTexto = $('[data-nota-texto]', ficha);
    var texto = campoTexto.value.trim();
    if (!texto) { campoTexto.focus(); return; }
    var id = ficha.getAttribute('data-id');
    api('POST', '/leads/' + encodeURIComponent(id) + '/notas', { texto: texto }).then(function (det) {
      campoTexto.value = '';
      preencherFicha(det);
      avisar('Nota salva.');
    }).catch(falhou);
  });

  /* ----------------------------------------------------------- correção */

  var modalCor = $('[data-corrigir-modal]');
  var formCor = $('[data-corrigir-form]');
  var campoCor = $('[data-cor-campo]');
  var valorCor = $('[data-cor-valor]');
  var erroCor = $('[data-cor-erro]');

  $('[data-corrigir]', ficha).addEventListener('click', function () {
    campoCor.value = 'celular';
    valorCor.value = '';
    erroCor.hidden = true;
    modalCor.showModal();
    campoCor.focus();
  });
  $('[data-cor-cancelar]').addEventListener('click', function () { modalCor.close(); });
  formCor.addEventListener('submit', function (e) {
    e.preventDefault();
    var valor = valorCor.value.trim();
    if (!valor) { erroCor.textContent = 'Digite o valor correto.'; erroCor.hidden = false; valorCor.focus(); return; }
    var id = ficha.getAttribute('data-id');
    api('POST', '/leads/' + encodeURIComponent(id) + '/corrigir', { campo: campoCor.value, valor: valor }).then(function (det) {
      modalCor.close();
      preencherFicha(det);
      carregarLeads().catch(function () {});
      avisar('Dado corrigido. A correção foi registrada na auditoria.');
    }).catch(function (err) {
      if (err.message === 'sessao') return;
      erroCor.textContent = err.status === 422 ? 'Valor inválido para esse campo. Confira e tente de novo.' : err.message;
      erroCor.hidden = false;
    });
  });

  /* ----------------------------------------------------------- exclusão */

  var modalExc = $('[data-excluir-modal]');
  var formExc = $('[data-excluir-form]');
  var campoExc = $('[data-exc-protocolo]');
  var erroExc = $('[data-exc-erro]');

  $('[data-excluir]', ficha).addEventListener('click', function () {
    campoExc.value = '';
    erroExc.hidden = true;
    modalExc.showModal();
    campoExc.focus();
  });
  $('[data-exc-cancelar]').addEventListener('click', function () { modalExc.close(); });
  formExc.addEventListener('submit', function (e) {
    e.preventDefault();
    var id = ficha.getAttribute('data-id');
    var protocolo = ficha.getAttribute('data-protocolo');
    if (campoExc.value.trim().toUpperCase() !== protocolo) {
      erroExc.textContent = 'O protocolo digitado não confere.';
      erroExc.hidden = false;
      campoExc.focus();
      return;
    }
    api('POST', '/leads/' + encodeURIComponent(id) + '/excluir', { confirmacao: protocolo }).then(function () {
      modalExc.close();
      ficha.close();
      estado.leads = estado.leads.filter(function (l) { return l.id !== id; });
      renderizarQuadro();
      avisar('Dados pessoais do pedido ' + protocolo + ' excluídos.');
    }).catch(function (err) {
      if (err.message === 'sessao') return;
      erroExc.textContent = err.message;
      erroExc.hidden = false;
    });
  });

  /* =========================================================== CONTATOS */

  var contLinhas = $('[data-cont-linhas]');
  var contFiltros = $('[data-cont-filtros]');
  var filtroContatos = criarFiltroDatas($('[data-filtro-datas="contatos"]'), {
    nome: 'contatos', rotulo: 'Chegaram', qualquer: 'Em qualquer data',
    aoMudar: function () { if (estado.rotulos) renderizarContatos(); }
  });

  function carregarContatos() {
    return api('GET', '/contatos').then(function (d) {
      estado.contatos = d.contatos;
      renderizarContatos();
    }).catch(falhou);
  }

  function renderizarContatos() {
    var prioridades = estado.rotulos.prioridades;
    var todos = visiveis(estado.contatos).filter(function (c) { return filtroContatos.contem(c.criado_em); });
    var contagem = {};
    todos.forEach(function (c) { contagem[c.prioridade] = (contagem[c.prioridade] || 0) + 1; });

    limpar(contFiltros);
    var chipTodos = el('button', 'filtro', 'Todos (' + numero.format(todos.length) + ')');
    chipTodos.type = 'button';
    chipTodos.setAttribute('aria-pressed', String(!estado.filtroPrioridade));
    chipTodos.addEventListener('click', function () { estado.filtroPrioridade = null; renderizarContatos(); });
    contFiltros.appendChild(chipTodos);
    Object.keys(prioridades).forEach(function (p) {
      var chip = el('button', 'filtro filtro-prioridade');
      chip.type = 'button';
      chip.setAttribute('data-prioridade', p);
      chip.setAttribute('aria-pressed', String(estado.filtroPrioridade === p));
      chip.appendChild(el('span', 'prioridade-ponto'));
      chip.appendChild(doc.createTextNode(prioridades[p] + ' (' + numero.format(contagem[p] || 0) + ')'));
      chip.addEventListener('click', function () {
        estado.filtroPrioridade = estado.filtroPrioridade === p ? null : p;
        renderizarContatos();
      });
      contFiltros.appendChild(chip);
    });

    var lista = estado.filtroPrioridade ? todos.filter(function (c) { return c.prioridade === estado.filtroPrioridade; }) : todos;
    limpar(contLinhas);
    if (!lista.length) {
      var tr = el('tr');
      var td = el('td', 'tabela-vazia', estado.busca || estado.filtroPrioridade || filtroContatos.ativo() ? 'Nenhum contato com esses filtros.' : 'Nenhum contato ainda. Os pedidos do site aparecem aqui assim que chegam. Quem ligar, mandar mensagem ou vier pessoalmente, cadastre em "Cadastrar contato".');
      td.colSpan = 7;
      tr.appendChild(td);
      contLinhas.appendChild(tr);
    }
    lista.forEach(function (c) { contLinhas.appendChild(linhaContato(c)); });

    var manuais = todos.filter(function (c) { return c.tipo === 'manual'; }).length;
    var pedidos = todos.length - manuais;
    var partes = [];
    if (pedidos || !manuais) partes.push(plural(pedidos, 'pedido', 'pedidos'));
    if (manuais) partes.push(plural(manuais, 'contato cadastrado à mão', 'contatos cadastrados à mão'));
    var urgentes = contagem.urgente || 0;
    $('[data-cont-resumo]').textContent = partes.join(' e ') +
      (urgentes ? ', ' + plural(urgentes, 'urgente', 'urgentes') : '') + '. Os mais urgentes ficam no topo.';
    focarContato();
  }

  // A lista é redesenhada a cada mudança; o foco volta para a linha do contato que acabou de mudar.
  function focarContato() {
    var foco = estado.contatoFoco;
    estado.contatoFoco = null;
    if (!foco) return;
    if (foco.lista) { contLinhas.closest('.tabela-wrap').focus(); return; }
    var tr = $$('tr[data-id]', contLinhas).filter(function (t) { return t.getAttribute('data-id') === foco.id; })[0];
    if (!tr) {
      if (foco.foraDaLista) avisar(foco.foraDaLista);
      return;
    }
    if (foco.novo) tr.classList.add('is-novo');
    var alvo = $('[data-acao="' + foco.acao + '"]', tr);
    if (!alvo) {
      // O nome, e não um botão do fim da linha: no celular a tabela rola de lado e o nome sumiria.
      alvo = $('.cont-nome', tr);
      alvo.tabIndex = -1;
      alvo.addEventListener('blur', function () { alvo.removeAttribute('tabindex'); }, { once: true });
    }
    alvo.focus();
  }

  function celulaPrioridade(c) {
    var tdP = el('td', 'cont-prioridade');
    var marca = el('span', 'prioridade-marca');
    marca.appendChild(el('span', 'prioridade-ponto'));
    marca.appendChild(el('span', 'prioridade-nome', rotulo('prioridades', c.prioridade)));
    tdP.appendChild(marca);
    tdP.appendChild(el('span', 'cont-motivo', c.prioridade_motivo));
    return tdP;
  }

  function celulaCanais(c) {
    var tdK = el('td', 'cont-canais');
    if (c.celular) {
      var zap = el('a', 'cont-canal', c.celular);
      zap.href = 'https://wa.me/55' + c.celular_digitos;
      zap.target = '_blank';
      zap.rel = 'noopener noreferrer';
      zap.setAttribute('aria-label', 'Abrir WhatsApp com ' + c.nome + ', ' + c.celular);
      tdK.appendChild(zap);
    }
    if (c.email) {
      var mail = el('a', 'cont-canal', c.email);
      mail.href = 'mailto:' + c.email;
      tdK.appendChild(mail);
    }
    return tdK;
  }

  function linhaContato(c) {
    var tr = el('tr', 'cont-linha');
    tr.setAttribute('data-prioridade', c.prioridade);
    tr.setAttribute('data-id', c.id);
    tr.appendChild(celulaPrioridade(c));
    if (c.tipo === 'manual') { preencherManual(tr, c); return tr; }

    var tdC = el('td');
    tdC.appendChild(el('span', 'cont-nome', c.nome));
    tdC.appendChild(el('span', 'cont-sub', c.protocolo + ', ' + moeda.format(c.valor) + ' em ' + c.parcelas + 'x'));
    if (c.publico_protegido) tdC.appendChild(el('span', 'selo selo-protegido', '60+ ou aposentado: veja as regras na ficha'));
    tr.appendChild(tdC);

    var tdD = el('td');
    tdD.appendChild(el('span', 'cont-data', fmtDataHora(c.criado_em)));
    tdD.appendChild(el('span', 'cont-sub', haQuanto(c.criado_em)));
    tr.appendChild(tdD);

    var tdE = el('td');
    var pill = el('span', 'status-pill', rotulo('status', c.status));
    pill.setAttribute('data-status', c.status);
    tdE.appendChild(pill);
    tr.appendChild(tdE);

    tr.appendChild(celulaCanais(c));

    tr.appendChild(el('td', 'cont-ofertas', c.marketing_optin ? 'Aceita' : 'Não aceita'));

    var tdA = el('td');
    var abrir = el('button', 'btn btn-ghost btn-sm', 'Abrir ficha');
    abrir.type = 'button';
    abrir.setAttribute('data-acao', 'ficha');
    abrir.setAttribute('aria-label', 'Abrir ficha de ' + c.nome);
    abrir.addEventListener('click', function () { abrirFicha(c.id); });
    tdA.appendChild(abrir);
    tr.appendChild(tdA);
    return tr;
  }

  /* ---------------------------------------------- contato cadastrado à mão */

  // Ainda não há pedido (nem ficha): as ações ficam na própria linha. Quando a pessoa manda o
  // formulário do site com o mesmo CPF, o servidor troca o cadastro pelo pedido e anota na ficha.
  function preencherManual(tr, c) {
    var tdC = el('td');
    tdC.appendChild(el('span', 'cont-nome', c.nome));
    tdC.appendChild(el('span', 'cont-sub', 'CPF ' + c.cpf_mascarado + (c.cadastrado_por ? ', cadastrado por ' + c.cadastrado_por : '')));
    tdC.appendChild(el('span', 'selo selo-manual', 'Cadastro manual'));
    tr.appendChild(tdC);

    var tdD = el('td');
    tdD.appendChild(el('span', 'cont-data', fmtDataHora(c.criado_em)));
    tdD.appendChild(el('span', 'cont-sub', haQuanto(c.criado_em)));
    if (c.origem && c.origem !== 'nao_informado') tdD.appendChild(el('span', 'cont-sub', 'Como chegou: ' + c.origem_rotulo));
    tr.appendChild(tdD);

    var tdE = el('td');
    var pill = el('span', 'status-pill', 'Sem pedido');
    pill.setAttribute('data-status', 'sem_pedido');
    tdE.appendChild(pill);
    tdE.appendChild(el('span', 'cont-sub', c.contatado_em
      ? 'Contatado em ' + fmtDataHora(c.contatado_em) + (c.contatado_por ? ' por ' + c.contatado_por : '')
      : 'Ainda sem contato'));
    tr.appendChild(tdE);

    tr.appendChild(celulaCanais(c));
    tr.appendChild(el('td', 'cont-ofertas', 'Pediu contato'));

    var tdA = el('td');
    var acoes = el('div', 'cont-acoes');
    var form = el('a', 'btn btn-ghost btn-sm', 'Mandar o formulário');
    form.href = 'https://wa.me/55' + c.celular_digitos + '?text=' + encodeURIComponent(mensagemFormulario(c));
    form.target = '_blank';
    form.rel = 'noopener noreferrer';
    form.setAttribute('data-acao', 'formulario');
    form.setAttribute('aria-label', 'Mandar o formulário para ' + c.nome + ' pelo WhatsApp (abre em nova aba)');
    acoes.appendChild(form);

    var feito = el('button', 'btn btn-ghost btn-sm', c.contatado_em ? 'Desmarcar contato' : 'Marcar como contatado');
    feito.type = 'button';
    feito.setAttribute('data-acao', 'contatado');
    feito.setAttribute('aria-label', (c.contatado_em ? 'Desmarcar contato com ' : 'Marcar como contatado: ') + c.nome);
    feito.addEventListener('click', function () { marcarContatado(c, feito); });
    acoes.appendChild(feito);

    if (estado.papel === 'admin') {
      var exc = el('button', 'btn btn-ghost btn-sm btn-perigo', 'Excluir');
      exc.type = 'button';
      exc.setAttribute('data-acao', 'excluir');
      exc.setAttribute('aria-label', 'Excluir o cadastro de ' + c.nome);
      exc.addEventListener('click', function () { excluirContato(c); });
      acoes.appendChild(exc);
    }
    tdA.appendChild(acoes);
    tr.appendChild(tdA);
  }

  function linkFormulario() { return (estado.site || window.location.origin) + '/#cotacao'; }

  // Mensagem pronta para o WhatsApp. Só o primeiro nome e o link: nada de valor, taxa ou promessa.
  function mensagemFormulario(c) {
    return 'Olá, ' + String(c.nome).split(' ')[0] + '! Aqui é da GiroCred. Para seguir com a sua cotação, é só preencher o formulário neste link: ' +
      linkFormulario() + '\n\nQualquer dúvida, responda esta mensagem.';
  }

  function marcarContatado(c, botao) {
    botao.disabled = true;
    api('POST', '/contatos/' + encodeURIComponent(c.id) + '/contatado', { contatado: !c.contatado_em }).then(function (novo) {
      estado.contatoFoco = { id: c.id, acao: 'contatado' };
      avisar(novo.contatado_em ? 'Contato com ' + c.nome + ' marcado como feito.' : 'Contato com ' + c.nome + ' desmarcado.');
      return carregarContatos();
    }).catch(falhou).then(function () { botao.disabled = false; });
  }

  function excluirContato(c) {
    confirmar('Excluir o cadastro de ' + c.nome + '?',
      'Os dados saem do CRM agora e não dá para desfazer. A auditoria guarda só que o cadastro foi excluído, sem os dados da pessoa.',
      'Excluir cadastro').then(function (ok) {
      if (!ok) return;
      api('POST', '/contatos/' + encodeURIComponent(c.id) + '/excluir').then(function () {
        avisar('Cadastro de ' + c.nome + ' excluído.');
        estado.contatoFoco = { lista: true };      // a linha sumiu: o foco vai para a lista
        return carregarContatos();
      }).catch(falhou);
    });
  }

  /* ---------------------------------------- janela "Cadastrar contato" */

  var modalNc = $('[data-nc-modal]');
  var formNc = $('[data-nc-form]');
  var origemNc = $('[data-nc-origem]');
  var acaoCpfNc = $('[data-nc-acao-cpf]');
  var salvarNc = $('[data-nc-salvar]');
  var CAMPOS_NC = ['nome', 'cpf', 'celular', 'email', 'pediu_contato'];
  var ERRO_NC = { nome: 'nc-nome-erro', cpf: 'nc-cpf-erro', celular: 'nc-celular-erro', email: 'nc-email-erro', pediu_contato: 'nc-aceite-erro' };
  var MSG_NC = {
    nome: 'Escreva o nome completo, só com letras. Ex.: Maria da Silva',
    cpf: 'CPF inválido. Confira os 11 números.',
    celular: 'Informe o celular com DDD, 11 números. Ex.: (11) 91234-5678',
    email: 'E-mail inválido. Ex.: nome@email.com',
    pediu_contato: 'Marque esta opção para cadastrar. Só cadastre quem pediu ou aceitou o contato.'
  };
  var acaoCpf = null;      // depois de um CPF repetido: abrir o pedido ou mostrar o contato que já existe

  function digitos(v) { return String(v || '').replace(/\D+/g, ''); }
  function mascaraCpf(v) {
    var d = digitos(v).slice(0, 11);
    if (d.length > 9) return d.replace(/^(\d{3})(\d{3})(\d{3})(\d{1,2})$/, '$1.$2.$3-$4');
    if (d.length > 6) return d.replace(/^(\d{3})(\d{3})(\d{1,3})$/, '$1.$2.$3');
    if (d.length > 3) return d.replace(/^(\d{3})(\d{1,3})$/, '$1.$2');
    return d;
  }
  function celularSemPais(v) {
    var d = digitos(v);
    return d.length > 11 && d.indexOf('55') === 0 ? d.slice(2) : d;     // +55 colado na frente
  }
  function mascaraCelular(v) {
    var d = celularSemPais(v).slice(0, 11);
    if (d.length > 10) return d.replace(/^(\d{2})(\d{5})(\d{4})$/, '($1) $2-$3');
    if (d.length > 6) return d.replace(/^(\d{2})(\d{4})(\d{0,4})$/, '($1) $2-$3');
    if (d.length > 2) return d.replace(/^(\d{2})(\d{0,5})$/, '($1) $2');
    return d.length ? '(' + d : '';
  }
  function cpfValido(cpf) {
    if (cpf.length !== 11 || /^(\d)\1{10}$/.test(cpf)) return false;
    for (var t = 9; t < 11; t++) {
      var soma = 0;
      for (var i = 0; i < t; i++) soma += Number(cpf[i]) * (t + 1 - i);
      if (((soma * 10) % 11) % 10 !== Number(cpf[t])) return false;
    }
    return true;
  }

  function campoNc(nome) { return $('[data-nc-campo="' + nome + '"]', formNc); }

  function lerNc() {
    return {
      nome: campoNc('nome').value.replace(/\s+/g, ' ').trim(),
      cpf: digitos(campoNc('cpf').value),
      celular: celularSemPais(campoNc('celular').value),
      email: campoNc('email').value.trim().toLowerCase(),
      origem: origemNc.value,
      pediu_contato: campoNc('pediu_contato').checked
    };
  }

  // As mesmas regras do servidor, para avisar antes de enviar.
  function problemasNc(d) {
    var p = [];
    if (d.nome.length < 5 || d.nome.length > 120 || d.nome.split(' ').length < 2 || !/^[A-Za-zÀ-ÖØ-öø-ÿ' .-]+$/.test(d.nome)) p.push('nome');
    if (!cpfValido(d.cpf)) p.push('cpf');
    if (!/^[1-9][1-9]9\d{8}$/.test(d.celular)) p.push('celular');
    if (d.email.length > 160 || !/^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,24}$/.test(d.email)) p.push('email');
    if (!d.pediu_contato) p.push('pediu_contato');
    return p;
  }

  function limparErroNc(nome) {
    campoNc(nome).removeAttribute('aria-invalid');
    var erro = doc.getElementById(ERRO_NC[nome]);
    erro.textContent = '';
    erro.hidden = true;
    if (nome === 'pediu_contato') $('[data-nc-check]').classList.remove('is-invalid');
    if (nome === 'cpf') { acaoCpf = null; acaoCpfNc.hidden = true; }
  }

  function mostrarErrosNc(campos, mensagens) {
    CAMPOS_NC.forEach(limparErroNc);
    campos.forEach(function (nome) {
      campoNc(nome).setAttribute('aria-invalid', 'true');
      var erro = doc.getElementById(ERRO_NC[nome]);
      erro.textContent = (mensagens && mensagens[nome]) || MSG_NC[nome];
      erro.hidden = false;
      if (nome === 'pediu_contato') $('[data-nc-check]').classList.add('is-invalid');
    });
    var primeiro = CAMPOS_NC.filter(function (n) { return campos.indexOf(n) !== -1; })[0];
    if (primeiro) campoNc(primeiro).focus();
  }

  function preencherOrigens() {
    if (origemNc.options.length > 1 || !estado.rotulos) return;
    var origens = estado.rotulos.origens_contato || {};
    Object.keys(origens).forEach(function (k) {
      var o = el('option', null, origens[k]);
      o.value = k;
      origemNc.appendChild(o);
    });
  }

  $('[data-nc-abrir]').addEventListener('click', function () {
    formNc.reset();
    CAMPOS_NC.forEach(limparErroNc);
    preencherOrigens();
    salvarNc.disabled = false;
    modalNc.showModal();
    campoNc('nome').focus();
  });
  $('[data-nc-cancelar]').addEventListener('click', function () { modalNc.close(); });

  campoNc('cpf').addEventListener('input', function () {
    var v = mascaraCpf(this.value);
    if (v !== this.value) this.value = v;
  });
  campoNc('celular').addEventListener('input', function () {
    var v = mascaraCelular(this.value);
    if (v !== this.value) this.value = v;
  });
  // Campo marcado com erro: o aviso some assim que o valor fica certo.
  formNc.addEventListener('input', function (e) {
    var nome = e.target.getAttribute('data-nc-campo');
    if (!nome || e.target.getAttribute('aria-invalid') !== 'true') return;
    if (nome === 'cpf' && acaoCpf) { limparErroNc('cpf'); return; }
    if (problemasNc(lerNc()).indexOf(nome) === -1) limparErroNc(nome);
  });

  acaoCpfNc.addEventListener('click', function () {
    var alvo = acaoCpf;
    if (!alvo) return;
    modalNc.close();
    if (alvo.tipo === 'pedido') { abrirFicha(alvo.id); return; }
    estado.contatoFoco = { id: alvo.id, acao: 'nome', novo: true, foraDaLista: 'Esse contato não aparece com os filtros escolhidos agora.' };
    carregarContatos();
  });

  formNc.addEventListener('submit', function (e) {
    e.preventDefault();
    var dados = lerNc();
    var problemas = problemasNc(dados);
    if (problemas.length) { mostrarErrosNc(problemas); return; }
    CAMPOS_NC.forEach(limparErroNc);
    salvarNc.disabled = true;
    api('POST', '/contatos', dados).then(function (c) {
      modalNc.close();
      estado.contatoFoco = { id: c.id, acao: 'nome', novo: true,
        foraDaLista: 'Contato de ' + c.nome + ' cadastrado. Ele não aparece com os filtros escolhidos agora.' };
      avisar('Contato de ' + c.nome + ' cadastrado, com prioridade ' + rotulo('prioridades', c.prioridade).toLowerCase() + '.');
      return carregarContatos();
    }).catch(function (err) {
      if (err.message === 'sessao') return;
      var resposta = err.dados || {};
      if (err.status === 409) {
        mostrarErrosNc(['cpf'], { cpf: err.message });
        if (resposta.lead_id) acaoCpf = { tipo: 'pedido', id: resposta.lead_id };
        else if (resposta.contato_id) acaoCpf = { tipo: 'contato', id: resposta.contato_id };
        if (acaoCpf) {
          acaoCpfNc.textContent = acaoCpf.tipo === 'pedido' ? 'Abrir o pedido' : 'Ver o contato na lista';
          acaoCpfNc.hidden = false;
        }
        return;
      }
      var campos = (err.status === 422 && resposta.campos || []).filter(function (n) { return MSG_NC[n]; });
      if (campos.length) { mostrarErrosNc(campos); return; }
      avisar(err.status ? err.message : 'Não foi possível salvar. Confira a conexão e tente de novo.', true);
    }).then(function () { salvarNc.disabled = false; });
  });

  /* ======================================================== INDICADORES */

  // Gráficos em graficos.js; aqui ficam os dados, o período, as escolhas e a exportação.
  var G = window.Graficos;
  var CORES = {
    serie: '#2E86C1',                       // uma série só (barras de perfil)
    atualEscuro: '#8FE3BD',                 // menta da marca no cartão preto
    anteriorEscuro: '#8A9198',
    neutro: '#55595D',
    // Cores das etapas: as mesmas da lista do funil (âmbar, violeta, azul, verde, vermelho, cinza).
    etapa: { esperando: '#B8860B', em_analise: '#6A4CE2', aprovado: '#2E86C1', contratado: '#138A63', negado: '#D64545', desistiu: '#7D848C' },
    // Categorias sem ordem (rosca): paleta validada para daltonismo; a 6ª fatia vira "Outros".
    categorias: ['#257DE0', '#F47230', '#00B894', '#F2A600', '#EE7FAC'],
    outros: '#9AA0A6',
    // Categorias em ordem (renda, valor, parcelas) e mapa de calor: um azul, do claro ao escuro.
    ordem: ['#84B9F3', '#5FA3EE', '#338CED', '#2370CD', '#1757AC', '#0E3D7E'],
    calor: ['#B6D5F8', '#84B9F3', '#519CED', '#2370CD', '#0F4A96'],
    zero: '#EEF1F3'
  };

  var METRICAS = {
    pedidos: { nome: 'Pedidos de crédito', curto: 'pedidos', unidade: ['pedido', 'pedidos'], formato: 'numero', subir: 'bom' },
    valor_total: { nome: 'Valor pedido', curto: 'pedidos em valor', formato: 'moeda', subir: 'bom' },
    visitantes: { nome: 'Visitantes no site', curto: 'visitantes', unidade: ['visitante', 'visitantes'], formato: 'numero', subir: 'bom' },
    conversao: { nome: 'Pedidos a cada 100 visitantes', curto: 'pedidos a cada 100 visitantes', formato: 'decimal', subir: 'bom', razao: ['pedidos', 'visitantes', 100] },
    aprovados: { nome: 'Aprovadas', curto: 'aprovadas', unidade: ['aprovada', 'aprovadas'], formato: 'numero', subir: 'bom' },
    contratados: { nome: 'Contratadas', curto: 'contratadas', unidade: ['contratada', 'contratadas'], formato: 'numero', subir: 'bom' },
    valor_contratado: { nome: 'Valor dos contratos', curto: 'em contratos', formato: 'moeda', subir: 'bom' },
    negados: { nome: 'Negadas', curto: 'negadas', unidade: ['negada', 'negadas'], formato: 'numero', subir: 'ruim' },
    desistencias: { nome: 'Desistências', curto: 'desistências', unidade: ['desistência', 'desistências'], formato: 'numero', subir: 'ruim' },
    valor_medio: { nome: 'Valor médio pedido', curto: 'de valor médio', formato: 'moeda', subir: 'neutro', razao: ['valor_total', 'pedidos', 1] }
  };
  var KPIS = ['pedidos', 'valor_total', 'conversao', 'aprovados', 'contratados', 'valor_contratado', 'negados', 'desistencias'];
  var SERIES = ['pedidos', 'valor_total', 'valor_medio', 'visitantes', 'conversao', 'aprovados', 'contratados', 'valor_contratado', 'negados', 'desistencias'];

  var BLOCOS = [
    ['resumo', 'Números do período'],
    ['evolucao', 'Evolução no tempo'],
    ['funil', 'Do pedido ao contrato'],
    ['situacao', 'Onde estão hoje os pedidos'],
    ['origem', 'De onde vêm os pedidos'],
    ['desfechos', 'Desfechos no tempo'],
    ['tempos', 'Tempo de atendimento'],
    ['renda', 'Renda declarada'],
    ['ocupacao', 'Ocupação'],
    ['valor', 'Valor pedido'],
    ['parcelas', 'Parcelas'],
    ['negativas', 'Por que negamos'],
    ['desistencias', 'Por que desistiram'],
    ['horarios', 'Quando os pedidos chegam']
  ];

  estado.ind = {
    atalho: '30', de: null, ate: null,
    agrupar: null,          // null = automático pelo tamanho do período
    serie: 'pedidos', forma: 'colunas', comparar: true, tabelas: false,
    formas: { situacao: 'barra', renda: 'barras', ocupacao: 'barras', valor: 'barras', parcelas: 'barras', origem: 'barras', negativas: 'barras', desistencias: 'barras' },
    desfechos: 'quantidade', horarios: 'mapa'
  };

  var indConteudo = $('[data-ind-conteudo]');
  var indBlocos = $('[data-ind-blocos]');
  var indForm = $('[data-ind-datas]');
  var indDe = $('[data-ind-de]');
  var indAte = $('[data-ind-ate]');
  var indErro = $('[data-ind-erro]');
  limitarCampoData(indDe);
  limitarCampoData(indAte);

  var diaLongo = new Intl.DateTimeFormat('pt-BR', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
  var diaMes = new Intl.DateTimeFormat('pt-BR', { day: 'numeric', month: 'short' });
  var mesCurto = new Intl.DateTimeFormat('pt-BR', { month: 'short', year: '2-digit' });
  var mesLongo = new Intl.DateTimeFormat('pt-BR', { month: 'long', year: 'numeric' });
  function dataDe(iso) { var p = iso.split('-'); return new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2] || 1)); }
  function diasEntre(de, ate) { return Math.round((dataDe(ate) - dataDe(de)) / 86400000) + 1; }

  // Formata um número solto (usado também pela aba Relatórios).
  function fmtValor(v, formato) {
    if (v === null || v === undefined) return '—';
    if (formato === 'moeda') return moeda.format(v);
    if (formato === 'decimal') return decimal1.format(v);
    return numero.format(v);
  }

  function fmtMetrica(v, campo) {
    var f = METRICAS[campo].formato;
    if (v === null || v === undefined) return '—';
    if (f === 'moeda') return moeda.format(Math.round(v));
    if (f === 'decimal') return decimal1.format(v);
    return numero.format(Math.round(v * 10) / 10);
  }
  function fmtEixo(v, campo) {
    var f = METRICAS[campo].formato;
    if (f === 'moeda') return v >= 1000 ? moedaCompacta.format(v) : moeda.format(v);
    if (f === 'decimal') return decimal1.format(v);
    return v >= 10000 ? numeroCompacto.format(v) : numero.format(v);
  }
  function unidade(campo) {
    var m = METRICAS[campo];
    return function (v) { return m.unidade ? (v === 1 ? m.unidade[0] : m.unidade[1]) : ''; };
  }
  function fmtHoras(h) {
    if (h === null || h === undefined) return '—';
    if (h < 1) return 'menos de 1 hora';
    if (h < 48) return decimal1.format(h).replace(',0', '') + (h < 2 ? ' hora' : ' horas');
    var d = h / 24;
    return decimal1.format(d).replace(',0', '') + ' dias';
  }

  /* ------------------------------------------------------------ período */

  function periodoEscolhido() {
    var a = estado.ind.atalho;
    var hoje = hojeIso();
    if (a === 'datas') return { de: estado.ind.de, ate: estado.ind.ate };
    if (a === 'mes') return { de: hoje.slice(0, 8) + '01', ate: hoje };
    if (a === 'mes-passado') {
      var h = new Date();
      return { de: isoDia(new Date(h.getFullYear(), h.getMonth() - 1, 1)), ate: isoDia(new Date(h.getFullYear(), h.getMonth(), 0)) };
    }
    return { dias: Number(a) };
  }

  function agrupamento(n) {
    var escolhido = estado.ind.agrupar;
    if (escolhido === 'dia' && n > 92) escolhido = null;
    if (escolhido) return escolhido;
    return n <= 45 ? 'dia' : n <= 200 ? 'semana' : 'mes';
  }

  function carregarIndicadores() {
    var p = periodoEscolhido();
    var consulta = p.dias ? 'dias=' + p.dias : 'de=' + encodeURIComponent(p.de) + '&ate=' + encodeURIComponent(p.ate);
    indConteudo.classList.add('is-carregando');      // mantém o desenho anterior, mais apagado
    return api('GET', '/indicadores?' + consulta).then(function (d) {
      estado.indDados = d;
      renderizarIndicadores();
    }).catch(function (err) {
      if (err && err.message !== 'sessao' && estado.ind.atalho === 'datas') {
        indErro.textContent = err.message;
        indErro.hidden = false;
      } else {
        falhou(err);
      }
    }).then(function () { indConteudo.classList.remove('is-carregando'); });
  }

  $$('[data-ind-atalho]').forEach(function (b) {
    b.addEventListener('click', function () {
      var a = b.getAttribute('data-ind-atalho');
      $$('[data-ind-atalho]').forEach(function (o) { o.setAttribute('aria-pressed', String(o === b)); });
      var botaoDatas = $('[data-ind-atalho="datas"]');
      botaoDatas.setAttribute('aria-expanded', String(a === 'datas'));
      indForm.hidden = a !== 'datas';
      if (a === 'datas') {
        if (!indDe.value) {
          var d = estado.indDados;
          indDe.value = d ? d.de : somarDias(hojeIso(), -29);
          indAte.value = d ? d.ate : hojeIso();
        }
        indDe.focus();
        return;
      }
      estado.ind.atalho = a;
      indErro.hidden = true;
      carregarIndicadores();
    });
  });

  indForm.addEventListener('submit', function (e) {
    e.preventDefault();
    var de = indDe.value, ate = indAte.value;
    var erro = !de || !ate ? 'Escolha as duas datas.' : de > ate ? 'A data inicial precisa vir antes da final.'
      : de < limiteAntigo() ? 'Escolha datas dos últimos 2 anos.' : ate > hojeIso() ? 'A data final não pode ser depois de hoje.' : '';
    indErro.textContent = erro;
    indErro.hidden = !erro;
    [indDe, indAte].forEach(function (c) { if (erro) c.setAttribute('aria-invalid', 'true'); else c.removeAttribute('aria-invalid'); });
    if (erro) { indDe.focus(); return; }
    estado.ind.atalho = 'datas';
    estado.ind.de = de;
    estado.ind.ate = ate;
    carregarIndicadores();
  });

  $$('[data-agrupar]').forEach(function (b) {
    b.addEventListener('click', function () {
      if (b.getAttribute('aria-disabled') === 'true') return;
      estado.ind.agrupar = b.getAttribute('data-agrupar');
      renderizarIndicadores();
    });
  });
  $('[data-ind-comparar]').addEventListener('change', function () {
    estado.ind.comparar = this.checked;
    renderizarIndicadores();
  });
  $('[data-ind-tabela]').addEventListener('click', function () {
    estado.ind.tabelas = !estado.ind.tabelas;
    this.setAttribute('aria-pressed', String(estado.ind.tabelas));
    this.textContent = estado.ind.tabelas ? 'Esconder as tabelas' : 'Ver números em tabela';
    indConteudo.classList.toggle('com-tabelas', estado.ind.tabelas);
  });

  /* ------------------------------------------------------- agrupamento */

  function chaveGrupo(iso, modo) {
    if (modo === 'dia') return iso;
    if (modo === 'mes') return iso.slice(0, 7);
    var d = dataDe(iso);
    d.setDate(d.getDate() - ((d.getDay() + 6) % 7));       // semana começa na segunda
    return isoDia(d);
  }

  function agrupar(serie, modo) {
    var grupos = [], porChave = {};
    serie.forEach(function (l, i) {
      var k = chaveGrupo(l.dia, modo);
      var g = porChave[k];
      if (!g) { g = porChave[k] = { chave: k, de: l.dia, ate: l.dia, indices: [] }; grupos.push(g); }
      g.ate = l.dia;
      g.indices.push(i);
    });
    return grupos;
  }

  function valorGrupo(serie, indices, campo) {
    var m = METRICAS[campo];
    if (m.razao) {
      var a = 0, b = 0;
      indices.forEach(function (i) { a += serie[i][m.razao[0]] || 0; b += serie[i][m.razao[1]] || 0; });
      return b ? (a / b) * m.razao[2] : null;
    }
    return indices.reduce(function (s, i) { return s + (serie[i][campo] || 0); }, 0);
  }

  function rotuloGrupo(g, modo) {
    if (modo === 'dia') return fmtDia(g.de);
    if (modo === 'semana') return fmtDia(g.de);
    return mesCurto.format(dataDe(g.de)).replace('.', '').replace(' de ', ' ');
  }
  function tituloGrupo(de, ate, modo) {
    if (modo === 'dia') return diaLongo.format(dataDe(de));
    if (modo === 'semana') return de === ate ? diaLongo.format(dataDe(de)) : 'De ' + diaMes.format(dataDe(de)) + ' a ' + diaMes.format(dataDe(ate)) + ' de ' + ate.slice(0, 4);
    var mes = mesLongo.format(dataDe(de));
    var fimMes = isoDia(new Date(dataDe(de).getFullYear(), dataDe(de).getMonth() + 1, 0));
    if (de.slice(8) !== '01' || ate !== fimMes) mes += ' (de ' + fmtDia(de) + ' a ' + fmtDia(ate) + ')';
    return mes.charAt(0).toUpperCase() + mes.slice(1);
  }
  var POR = { dia: 'por dia', semana: 'por semana', mes: 'por mês' };

  /* ------------------------------------------------------------ blocos */

  // Um cartão com título, subtítulo, opções (botões segmentados) e a área do gráfico.
  function cartao(id, titulo, sub, extra) {
    var sec = el('section', 'ind-cartao' + (extra && extra.classe ? ' ' + extra.classe : ''));
    sec.setAttribute('data-bloco', id);
    sec.setAttribute('aria-labelledby', 'ind-t-' + id);
    var topo = el('header', 'ind-cartao-topo');
    var textos = el('div', 'ind-cartao-textos');
    var h = el('h2', 'ind-cartao-titulo', titulo);
    h.id = 'ind-t-' + id;
    textos.appendChild(h);
    if (sub) textos.appendChild(el('p', 'ind-cartao-sub', sub));
    topo.appendChild(textos);
    sec.appendChild(topo);
    return { sec: sec, topo: topo, textos: textos };
  }

  function segmentado(rotulo, opcoes, valor, aoEscolher) {
    var grupo = el('div', 'segmentado');
    grupo.setAttribute('role', 'group');
    grupo.setAttribute('aria-label', rotulo);
    opcoes.forEach(function (o) {
      var b = el('button', null, o[1]);
      b.type = 'button';
      b.setAttribute('aria-pressed', String(o[0] === valor));
      b.addEventListener('click', function () {
        if (o[0] === valor) return;
        aoEscolher(o[0]);
      });
      grupo.appendChild(b);
    });
    return grupo;
  }

  // Tabela "gêmea" de cada gráfico (aparece com "Ver números em tabela" e, se pedido, no PDF).
  function tabelaGemea(titulo, cabecalho, linhas, numericas) {
    var caixa = el('div', 'ind-gemea tabela-wrap');
    caixa.setAttribute('role', 'region');
    caixa.setAttribute('aria-label', titulo + ' em tabela');
    caixa.tabIndex = 0;
    var t = el('table', 'tabela tabela-compacta');
    var thead = el('thead');
    var tr = el('tr');
    cabecalho.forEach(function (c, i) {
      var th = el('th', numericas && numericas.indexOf(i) !== -1 ? 'num' : null, c);
      th.scope = 'col';
      tr.appendChild(th);
    });
    thead.appendChild(tr);
    t.appendChild(thead);
    var tbody = el('tbody');
    linhas.forEach(function (l) {
      var r = el('tr');
      l.forEach(function (v, i) {
        if (i === 0) { var th = el('th', null, v); th.scope = 'row'; r.appendChild(th); return; }
        r.appendChild(el('td', numericas && numericas.indexOf(i) !== -1 ? 'num' : null, v));
      });
      tbody.appendChild(r);
    });
    t.appendChild(tbody);
    caixa.appendChild(t);
    return caixa;
  }

  function delta(valor, anterior, campo) {
    var m = METRICAS[campo];
    var span = el('span', 'ind-delta');
    if (!estado.ind.comparar) return null;
    if (valor === null || valor === undefined || anterior === null || anterior === undefined) {
      span.textContent = 'Sem base para comparar';
      return span;
    }
    if (anterior === 0) {
      span.textContent = valor === 0 ? 'Igual ao período anterior' : 'Antes: zero';
      return span;
    }
    var pct = Math.round(((valor - anterior) / anterior) * 100);
    if (pct === 0) { span.textContent = 'Igual ao período anterior'; return span; }
    var subiu = pct > 0;
    var sentido = m.subir === 'neutro' ? 'neutro' : ((subiu === (m.subir === 'bom')) ? 'bom' : 'ruim');
    span.classList.add('is-' + sentido);
    span.appendChild(el('span', 'ind-seta', subiu ? '▲' : '▼'));
    span.appendChild(doc.createTextNode((subiu ? '+' : '') + pct + '% (antes: ' + fmtMetrica(anterior, campo) + ')'));
    return span;
  }

  function renderizarIndicadores() {
    var d = estado.indDados;
    if (!d) return;
    var n = d.serie.length;
    var modo = agrupamento(n);
    var comparar = estado.ind.comparar;
    var grupos = agrupar(d.serie, modo);

    $$('[data-agrupar]').forEach(function (b) {
      var v = b.getAttribute('data-agrupar');
      var bloqueado = v === 'dia' && n > 92;
      b.setAttribute('aria-pressed', String(v === modo));
      b.setAttribute('aria-disabled', String(bloqueado));
      b.title = bloqueado ? 'Para mais de 92 dias, agrupe por semana ou mês.' : '';
    });
    $('[data-ind-periodo]').textContent = 'De ' + fmtDia(d.de, true) + ' a ' + fmtDia(d.ate, true) + ' (' + plural(n, 'dia', 'dias') + ')' +
      (comparar ? ', comparado com ' + fmtDia(d.anterior_de, true) + ' a ' + fmtDia(d.anterior_ate, true) + '.' : '.');
    $('[data-boletim-meta]').textContent = 'De ' + fmtDia(d.de, true) + ' a ' + fmtDia(d.ate, true) +
      (comparar ? ', comparado com ' + fmtDia(d.anterior_de, true) + ' a ' + fmtDia(d.anterior_ate, true) : '') +
      '. Gerado em ' + fmtDataHora(d.gerado_em) + ' por ' + ($('[data-usuario]').textContent || '').trim() +
      '. Fonte: CRM GiroCred (pedidos do site e etapas registradas pela equipe). Sem dados pessoais.';

    G.soltarTodos(indBlocos);
    limpar(indBlocos);
    var ctx = { d: d, n: n, modo: modo, grupos: grupos, comparar: comparar };
    blocoResumo(ctx);
    blocoEvolucao(ctx);
    var dupla = el('div', 'ind-grade');
    indBlocos.appendChild(dupla);
    blocoFunil(ctx, dupla);
    var lado = el('div', 'ind-coluna');
    dupla.appendChild(lado);
    blocoSituacao(ctx, lado);
    blocoDistribuicao(ctx, lado, 'origem', 'De onde vêm os pedidos', [{ dados: d.por_origem }], false);
    blocoDesfechos(ctx);
    blocoTempos(ctx, indBlocos);
    var perfil = el('div', 'ind-grade ind-grade-perfil');
    indBlocos.appendChild(perfil);
    blocoDistribuicao(ctx, perfil, 'renda', 'Renda declarada', [{ dados: d.por_faixa_renda }], true);
    blocoDistribuicao(ctx, perfil, 'ocupacao', 'Ocupação', [{ dados: d.por_ocupacao }], false);
    blocoDistribuicao(ctx, perfil, 'valor', 'Valor pedido', [{ dados: d.por_valor }], true);
    blocoDistribuicao(ctx, perfil, 'parcelas', 'Parcelas', [{ dados: d.por_parcelas }], true);
    blocoDistribuicao(ctx, perfil, 'negativas', 'Por que negamos', [{ dados: d.motivos_negativa, um: 'negativa', varios: 'negativas' }],
      false, plural(somaDe(d.motivos_negativa), 'negativa registrada', 'negativas registradas') + ' no período.');
    blocoDistribuicao(ctx, perfil, 'desistencias', 'Por que desistiram', [{ dados: d.motivos_desistencia, um: 'desistência', varios: 'desistências' }],
      false, plural(somaDe(d.motivos_desistencia), 'desistência registrada', 'desistências registradas') + ' no período.');
    blocoHorarios(ctx);
  }

  function somaDe(lista) { return lista.reduce(function (s, x) { return s + x.quantidade; }, 0); }

  /* Números do período: cada número é um botão que leva a série para o gráfico principal. */
  function blocoResumo(ctx) {
    var d = ctx.d;
    var c = cartao('resumo', 'Números do período', null, { classe: 'ind-cartao-resumo' });
    c.topo.classList.add('visually-hidden-topo');
    var lista = el('ul', 'kpis');
    KPIS.forEach(function (campo) {
      var m = METRICAS[campo];
      var li = el('li');
      var b = el('button', 'kpi');
      b.type = 'button';
      b.setAttribute('aria-pressed', String(estado.ind.serie === campo));
      b.setAttribute('data-kpi', campo);
      b.appendChild(el('span', 'kpi-nome', m.nome));
      var linha = el('span', 'kpi-linha');
      linha.appendChild(el('span', 'kpi-valor', fmtMetrica(d.totais[campo], campo)));
      linha.appendChild(G.faisca(ctx.grupos.map(function (g) { return valorGrupo(d.serie, g.indices, campo); }), CORES.serie));
      b.appendChild(linha);
      if (campo === 'conversao') b.appendChild(el('span', 'kpi-extra', 'de ' + plural(d.totais.visitantes, 'visitante', 'visitantes')));
      var dl = delta(d.totais[campo], d.anterior[campo], campo);
      if (dl) b.appendChild(dl);
      b.addEventListener('click', function () {
        estado.ind.serie = campo;
        renderizarIndicadores();
        var alvo = $('[data-bloco="evolucao"]', indBlocos);
        if (alvo) {
          alvo.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
          var g = $('.grafico-svg', alvo);
          if (g) g.focus({ preventScroll: true });
        }
      });
      li.appendChild(b);
      lista.appendChild(li);
    });
    c.sec.appendChild(lista);
    c.sec.appendChild(el('p', 'ind-dica', 'Toque num número para ver a evolução dele no gráfico abaixo.'));
    c.sec.appendChild(tabelaGemea('Números do período', ['Indicador', 'No período', 'Período anterior'],
      KPIS.concat(['visitantes', 'valor_medio']).map(function (campo) {
        return [METRICAS[campo].nome, fmtMetrica(d.totais[campo], campo), fmtMetrica(d.anterior[campo], campo)];
      }), [1, 2]));
    indBlocos.appendChild(c.sec);
  }

  /* Evolução: o gráfico principal, num cartão escuro, com o número em destaque. */
  function blocoEvolucao(ctx) {
    var d = ctx.d, campo = estado.ind.serie, m = METRICAS[campo];
    var c = cartao('evolucao', m.nome + ' ' + POR[ctx.modo], null, { classe: 'ind-cartao-escuro ind-cartao-largo' });
    var opcoes = el('div', 'ind-cartao-opcoes');
    var campoSel = el('div', 'filtro-campo');
    var rot = el('label', null, 'Mostrar');
    rot.htmlFor = 'ind-serie';
    var sel = el('select', 'select select-sm');
    sel.id = 'ind-serie';
    SERIES.forEach(function (k) {
      var o = el('option', null, METRICAS[k].nome);
      o.value = k;
      sel.appendChild(o);
    });
    sel.value = campo;
    sel.addEventListener('change', function () { estado.ind.serie = sel.value; renderizarIndicadores(); var s = $('#ind-serie'); if (s) s.focus(); });
    campoSel.appendChild(rot);
    campoSel.appendChild(sel);
    opcoes.appendChild(campoSel);
    opcoes.appendChild(segmentado('Tipo de gráfico', [['colunas', 'Colunas'], ['linha', 'Linha'], ['area', 'Área']], estado.ind.forma, function (v) {
      estado.ind.forma = v;
      renderizarIndicadores();
      var b = $('[data-bloco="evolucao"] .segmentado [aria-pressed="true"]', indBlocos);
      if (b) b.focus();
    }));
    c.topo.appendChild(opcoes);

    var total = d.totais[campo];
    var destaque = el('div', 'ind-destaque');
    destaque.appendChild(el('span', 'ind-destaque-valor', fmtMetrica(total, campo)));
    var texto = el('span', 'ind-destaque-texto', (m.razao ? m.curto + ' no período' : m.curto + ' de ' + fmtDia(d.de) + ' a ' + fmtDia(d.ate)));
    destaque.appendChild(texto);
    var dl = delta(total, d.anterior[campo], campo);
    if (dl) {
      dl.classList.add('ind-delta-destaque');
      destaque.appendChild(dl);
    }
    c.sec.appendChild(destaque);

    var valores = ctx.grupos.map(function (g) { return valorGrupo(d.serie, g.indices, campo); });
    var anteriores = ctx.comparar ? ctx.grupos.map(function (g) { return valorGrupo(d.serie_anterior, g.indices, campo); }) : null;
    var media = null, rotuloMedia = '';
    if (!m.razao) {
      media = valores.reduce(function (s, v) { return s + (v || 0); }, 0) / valores.length;
      rotuloMedia = 'Média: ' + fmtMetrica(media, campo) + ' ' + POR[ctx.modo];
    } else if (total !== null && total !== undefined) {
      media = total;
      rotuloMedia = 'No período: ' + fmtMetrica(total, campo);
    }
    var area = el('div');
    c.sec.appendChild(area);
    var legenda = el('ul', 'legenda legenda-linha');
    function itemLegenda(cor, nome, classe) {
      var li = el('li');
      var k = el('span', 'legenda-chave ' + (classe || 'is-linha'));
      k.style.setProperty('--cor', cor);
      li.appendChild(k);
      li.appendChild(el('span', 'legenda-nome', nome));
      legenda.appendChild(li);
    }
    itemLegenda(CORES.atualEscuro, 'De ' + fmtDia(d.de) + ' a ' + fmtDia(d.ate), estado.ind.forma === 'colunas' ? 'is-bloco' : 'is-linha');
    if (ctx.comparar) itemLegenda(CORES.anteriorEscuro, 'De ' + fmtDia(d.anterior_de) + ' a ' + fmtDia(d.anterior_ate) + ' (período anterior)');
    if (media) itemLegenda('#FFFFFF', m.razao ? 'Valor do período' : 'Média ' + POR[ctx.modo], 'is-tracejada');
    c.sec.appendChild(legenda);
    indBlocos.appendChild(c.sec);

    var titulos = ctx.grupos.map(function (g) { return tituloGrupo(g.de, g.ate, ctx.modo); });
    // Na dica, o período anterior aparece como "em ter., 2 de nov. de 2026" ou "de 31/10 a 29/11/2024".
    var titulosAnt = ctx.grupos.map(function (g) {
      var a = d.serie_anterior[g.indices[0]].dia, b = d.serie_anterior[g.indices[g.indices.length - 1]].dia;
      return a === b ? 'em ' + diaLongo.format(dataDe(a)) : 'de ' + fmtDia(a) + ' a ' + fmtDia(b, true);
    });
    var u = unidade(campo);
    G.tempo(area, {
      rotulos: ctx.grupos.map(function (g) { return rotuloGrupo(g, ctx.modo); }),
      titulos: titulos, titulosAnterior: titulosAnt,
      atual: valores, anterior: anteriores, forma: estado.ind.forma,
      fmt: function (v) { return fmtMetrica(v, campo); }, fmtEixo: function (v) { return fmtEixo(v, campo); },
      inteiro: m.formato === 'numero', media: media, rotuloMedia: rotuloMedia, unidade: u,
      cor: CORES.atualEscuro, corAnterior: CORES.anteriorEscuro, escuro: true, altura: 300,
      descricao: m.nome + ' ' + POR[ctx.modo] + ', de ' + fmtDia(d.de, true) + ' a ' + fmtDia(d.ate, true) + '. Total: ' + fmtMetrica(total, campo) +
        '. Use as setas para percorrer o gráfico.',
      vazio: 'Nada de ' + m.nome.toLowerCase() + ' no período.'
    });

    var linhas = ctx.grupos.map(function (g, i) {
      var l = [titulos[i], fmtMetrica(valores[i], campo)];
      if (ctx.comparar) l.push(fmtMetrica(anteriores[i], campo));
      return l;
    });
    c.sec.appendChild(tabelaGemea(m.nome, ['Período', 'Valor'].concat(ctx.comparar ? ['Período anterior'] : []), linhas, [1, 2]));
  }

  /* Funil do período: dos pedidos que chegaram, quantos passaram por cada etapa. */
  function blocoFunil(ctx, onde) {
    var d = ctx.d;
    var c = cartao('funil', 'Do pedido ao contrato', 'Pedidos que chegaram no período e por onde já passaram.');
    var pedidos = d.funil[0].quantidade, contratos = d.funil[d.funil.length - 1].quantidade;
    var chamada = el('p', 'ind-chamada');
    if (pedidos) {
      chamada.appendChild(el('span', 'ind-chamada-numero', numero.format(Math.round((contratos / pedidos) * 100))));
      chamada.appendChild(el('span', 'ind-chamada-texto', 'de cada 100 pedidos viraram contrato'));
    }
    c.sec.appendChild(chamada);
    var area = el('div');
    c.sec.appendChild(area);
    onde.appendChild(c.sec);
    var cores = { pedidos: CORES.neutro, analisados: CORES.etapa.em_analise, aprovados: CORES.etapa.aprovado, contratados: CORES.etapa.contratado };
    G.funil(area, {
      etapas: d.funil.map(function (e) { return { rotulo: e.rotulo, valor: e.quantidade, cor: cores[e.etapa] }; }),
      fmt: function (v) { return numero.format(v); }, meia: true,
      descricao: 'Funil do período: ' + d.funil.map(function (e) { return e.rotulo + ', ' + numero.format(e.quantidade); }).join('; ') + '.',
      vazio: 'Nenhum pedido chegou no período.'
    });
    c.sec.appendChild(tabelaGemea('Do pedido ao contrato', ['Etapa', 'Pedidos', '% dos pedidos'],
      d.funil.map(function (e) { return [e.rotulo, numero.format(e.quantidade), pedidos ? Math.round((e.quantidade / pedidos) * 100) + '%' : '—']; }), [1, 2]));
  }

  /* Situação hoje dos pedidos do período (parte do todo). */
  function blocoSituacao(ctx, onde) {
    var d = ctx.d;
    var forma = estado.ind.formas.situacao;
    var c = cartao('situacao', 'Onde estão hoje os pedidos', 'Etapa atual dos pedidos que chegaram no período.');
    var opcoes = el('div', 'ind-cartao-opcoes');
    opcoes.appendChild(segmentado('Tipo de gráfico', [['barra', 'Barra'], ['rosca', 'Rosca']], forma, function (v) {
      estado.ind.formas.situacao = v;
      renderizarIndicadores();
    }));
    c.topo.appendChild(opcoes);
    var area = el('div', 'ind-area-situacao');
    c.sec.appendChild(area);
    onde.appendChild(c.sec);
    var itens = d.situacao.map(function (s) {
      return { rotulo: s.rotulo, valor: s.quantidade, cor: CORES.etapa[s.codigo] || CORES.outros };
    });
    var total = itens.reduce(function (a, it) { return a + it.valor; }, 0);
    var cfg = {
      itens: itens, fmt: function (v) { return numero.format(v); }, unidade: unidade('pedidos'), meia: true,
      centro: { valor: numero.format(total), rotulo: total === 1 ? 'pedido' : 'pedidos' },
      descricao: 'Etapa atual dos pedidos do período: ' + itens.map(function (it) { return it.rotulo + ', ' + numero.format(it.valor); }).join('; ') + '.',
      vazio: 'Nenhum pedido chegou no período.'
    };
    if (forma === 'rosca') G.rosca(area, cfg); else G.segmentos(area, cfg);
    c.sec.appendChild(tabelaGemea('Onde estão hoje os pedidos', ['Etapa', 'Pedidos', '% do total'],
      itens.map(function (it) { return [it.rotulo, numero.format(it.valor), total ? Math.round((it.valor / total) * 100) + '%' : '—']; }), [1, 2]));
  }

  /* Desfechos no tempo: contratadas, negadas e desistências empilhadas. */
  function blocoDesfechos(ctx) {
    var d = ctx.d;
    var modoGrafico = estado.ind.desfechos;
    var c = cartao('desfechos', 'Desfechos ' + POR[ctx.modo], 'Pela data em que o pedido chegou à etapa.', { classe: 'ind-cartao-largo' });
    var opcoes = el('div', 'ind-cartao-opcoes');
    opcoes.appendChild(segmentado('Mostrar', [['quantidade', 'Quantidade'], ['proporcao', 'Proporção']], modoGrafico, function (v) {
      estado.ind.desfechos = v;
      renderizarIndicadores();
    }));
    c.topo.appendChild(opcoes);
    var area = el('div');
    c.sec.appendChild(area);
    var grupos = [
      { nome: 'Contratadas', cor: CORES.etapa.contratado, campo: 'contratados' },
      { nome: 'Negadas', cor: CORES.etapa.negado, campo: 'negados' },
      { nome: 'Desistências', cor: CORES.etapa.desistiu, campo: 'desistencias' }
    ];
    grupos.forEach(function (g) { g.valores = ctx.grupos.map(function (gr) { return valorGrupo(d.serie, gr.indices, g.campo); }); });
    var legenda = el('ul', 'legenda legenda-linha');
    grupos.forEach(function (g) {
      var li = el('li');
      var k = el('span', 'legenda-chave is-bloco');
      k.style.setProperty('--cor', g.cor);
      li.appendChild(k);
      li.appendChild(el('span', 'legenda-nome', g.nome));
      li.appendChild(el('span', 'legenda-valor', numero.format(d.totais[g.campo])));
      legenda.appendChild(li);
    });
    c.sec.appendChild(legenda);
    indBlocos.appendChild(c.sec);
    var titulos = ctx.grupos.map(function (g) { return tituloGrupo(g.de, g.ate, ctx.modo); });
    G.empilhado(area, {
      rotulos: ctx.grupos.map(function (g) { return rotuloGrupo(g, ctx.modo); }), titulos: titulos,
      grupos: grupos, modo: modoGrafico, fmt: function (v) { return numero.format(v); },
      fmtEixo: function (v) { return numero.format(v); }, altura: 240,
      descricao: 'Desfechos ' + POR[ctx.modo] + ': ' + grupos.map(function (g) { return g.nome + ', ' + numero.format(d.totais[g.campo]); }).join('; ') +
        '. Use as setas para percorrer o gráfico.',
      vazio: 'Nenhum contrato, negativa ou desistência no período.'
    });
    c.sec.appendChild(tabelaGemea('Desfechos', ['Período', 'Contratadas', 'Negadas', 'Desistências'],
      ctx.grupos.map(function (g, i) {
        return [titulos[i]].concat(grupos.map(function (gr) { return numero.format(gr.valores[i]); }));
      }), [1, 2, 3]));
  }

  /* Distribuições (perfil, origem e motivos): barras ou rosca. Um cartão pode ter mais de uma lista. */
  function blocoDistribuicao(ctx, onde, id, titulo, partes, ordenado, subFixo) {
    var forma = estado.ind.formas[id];
    var somar = function (dados) { return dados.reduce(function (s, x) { return s + x.quantidade; }, 0); };
    var sub = subFixo || plural(somar(partes[0].dados), 'pedido', 'pedidos') + ' do período.';
    var c = cartao(id, titulo, sub);
    var opcoes = el('div', 'ind-cartao-opcoes');
    opcoes.appendChild(segmentado('Tipo de gráfico', [['barras', 'Barras'], ['rosca', 'Rosca']], forma, function (v) {
      estado.ind.formas[id] = v;
      renderizarIndicadores();
      var b = $('[data-bloco="' + id + '"] .segmentado [aria-pressed="true"]', indBlocos);
      if (b) b.focus();
    }));
    c.topo.appendChild(opcoes);
    onde.appendChild(c.sec);
    partes.forEach(function (parte, k) {
      var total = somar(parte.dados);
      var area = el('div');
      if (parte.titulo) {
        var sec = el('div', 'ind-subparte');
        var h = el('h3', 'ind-subtitulo', parte.titulo + ' ');
        h.appendChild(el('span', 'ind-subtitulo-n', '(' + plural(total, parte.um, parte.varios) + ')'));
        sec.appendChild(h);
        sec.appendChild(area);
        c.sec.appendChild(sec);
      } else {
        c.sec.appendChild(area);
      }
      var lista = ordenado ? parte.dados.slice()
        : parte.dados.filter(function (x) { return x.quantidade > 0; }).sort(function (a, b) { return b.quantidade - a.quantidade; });
      var n = lista.length;
      var itens = lista.map(function (x, i) {
        var cor = forma !== 'rosca' ? CORES.serie
          : ordenado ? CORES.ordem[Math.max(0, CORES.ordem.length - n + i)] : (CORES.categorias[i] || CORES.outros);
        return { rotulo: x.rotulo, valor: x.quantidade, cor: cor };
      });
      var nome = parte.titulo ? titulo + ': ' + parte.titulo.toLowerCase() : titulo;
      var cfg = {
        itens: itens, cor: CORES.serie, total: total, fmt: function (v) { return numero.format(v); }, meia: true,
        unidade: parte.um ? function (v) { return v === 1 ? parte.um : parte.varios; } : unidade('pedidos'), corOutros: CORES.outros,
        centro: { valor: numero.format(total), rotulo: parte.um ? (total === 1 ? parte.um : parte.varios) : (total === 1 ? 'pedido' : 'pedidos') },
        descricao: nome + ': ' + itens.map(function (it) { return it.rotulo + ', ' + numero.format(it.valor); }).join('; ') + '.',
        vazio: parte.um ? 'Nenhuma ' + parte.um + ' registrada no período.' : 'Nenhum pedido no período.'
      };
      if (forma === 'rosca') G.rosca(area, cfg); else G.barras(area, cfg);
      c.sec.appendChild(tabelaGemea(nome, [parte.titulo || titulo, 'Quantidade', '% do total'],
        lista.map(function (x) { return [x.rotulo, numero.format(x.quantidade), total ? Math.round((x.quantidade / total) * 100) + '%' : '—']; }), [1, 2]));
      if (k < partes.length - 1) c.sec.appendChild(el('hr', 'ind-divisor'));
    });
  }

  /* Quando chegam os pedidos: mapa dia da semana x hora, ou barras por hora / por dia. */
  function blocoHorarios(ctx) {
    var d = ctx.d, h = d.horarios;
    var modoH = estado.ind.horarios;
    var total = h.contagem.reduce(function (s, l) { return s + l.reduce(function (a, b) { return a + b; }, 0); }, 0);
    var c = cartao('horarios', 'Quando os pedidos chegam', 'Dia da semana e hora (de Brasília) em que o formulário foi enviado.', { classe: 'ind-cartao-largo' });
    var opcoes = el('div', 'ind-cartao-opcoes');
    opcoes.appendChild(segmentado('Mostrar', [['mapa', 'Mapa'], ['hora', 'Por hora'], ['dia', 'Por dia da semana']], modoH, function (v) {
      estado.ind.horarios = v;
      renderizarIndicadores();
    }));
    c.topo.appendChild(opcoes);
    var area = el('div');
    c.sec.appendChild(area);
    indBlocos.appendChild(c.sec);
    var porHora = [], porDia = h.contagem.map(function (l) { return l.reduce(function (a, b) { return a + b; }, 0); });
    for (var i = 0; i < 24; i++) porHora.push(h.contagem.reduce(function (s, l) { return s + l[i]; }, 0));
    var u = unidade('pedidos');
    if (modoH === 'mapa') {
      G.mapaCalor(area, {
        linhas: h.dias, valores: h.contagem, rampa: CORES.calor, corZero: CORES.zero,
        fmt: function (v) { return numero.format(v); }, unidade: u,
        descricao: 'Pedidos por dia da semana e hora. Use as setas para percorrer o mapa.', vazio: 'Nenhum pedido no período.'
      });
    } else if (modoH === 'hora') {
      G.tempo(area, {
        rotulos: porHora.map(function (_v, i) { return i + 'h'; }),
        titulos: porHora.map(function (_v, i) { return 'Das ' + i + 'h às ' + (i + 1) + 'h'; }),
        atual: porHora, anterior: null, forma: 'colunas', fmt: function (v) { return numero.format(v); },
        fmtEixo: function (v) { return numero.format(v); }, inteiro: true, unidade: u, cor: CORES.serie, pico: true, altura: 220,
        descricao: 'Pedidos por hora do dia. Use as setas para percorrer.', vazio: 'Nenhum pedido no período.'
      });
    } else {
      G.barras(area, {
        itens: h.dias.map(function (dia, i) { return { rotulo: dia, valor: porDia[i] }; }), cor: CORES.serie,
        total: total, fmt: function (v) { return numero.format(v); }, unidade: u,
        descricao: 'Pedidos por dia da semana: ' + h.dias.map(function (dia, i) { return dia + ', ' + porDia[i]; }).join('; ') + '.',
        vazio: 'Nenhum pedido no período.'
      });
    }
    var cab = ['Dia'];
    for (var hh = 0; hh < 24; hh++) cab.push(hh + 'h');
    cab.push('Total');
    var numericas = cab.map(function (_c, i) { return i; }).slice(1);
    c.sec.appendChild(tabelaGemea('Quando os pedidos chegam', cab,
      h.dias.map(function (dia, i) { return [dia].concat(h.contagem[i].map(function (v) { return numero.format(v); })).concat([numero.format(porDia[i])]); }), numericas));
  }

  /* Tempo de atendimento: medianas (metade dos pedidos levou menos que isso). */
  function blocoTempos(ctx, onde) {
    var t = ctx.d.tempos;
    var c = cartao('tempos', 'Tempo de atendimento', 'Metade dos pedidos do período levou até este tempo (mediana).', { classe: 'ind-cartao-largo' });
    var lista = el('ul', 'ind-tempos');
    [['primeiro_andamento', 'Até o primeiro andamento', 'saiu de "Esperando"'],
      ['decisao', 'Até a decisão', 'aprovado ou negado'],
      ['contrato', 'Até o contrato', 'contratado']].forEach(function (x) {
      var item = t[x[0]];
      var li = el('li', 'ind-tempo');
      li.appendChild(el('span', 'ind-tempo-nome', x[1]));
      li.appendChild(el('span', 'ind-tempo-valor', fmtHoras(item.horas)));
      li.appendChild(el('span', 'ind-tempo-base', item.pedidos ? 'Base: ' + plural(item.pedidos, 'pedido', 'pedidos') + ' que já ' + (item.pedidos === 1 ? 'chegou' : 'chegaram') + ' aí (' + x[2] + ').' : 'Nenhum pedido do período chegou aí ainda.'));
      lista.appendChild(li);
    });
    c.sec.appendChild(lista);
    onde.appendChild(c.sec);
  }

  /* ------------------------------------------------------------ exportar */

  var modalExp = $('[data-exportar-modal]');
  var formExp = $('[data-exportar-form]');
  var listaExp = $('[data-exp-lista]');
  var erroExp = $('[data-exp-erro]');
  var escolhaExp = null;

  $('[data-ind-exportar]').addEventListener('click', function () {
    if (!estado.indDados) return;
    limpar(listaExp);
    BLOCOS.forEach(function (b) {
      var li = el('li');
      var rot = el('label', 'exp-item');
      var caixa = el('input');
      caixa.type = 'checkbox';
      caixa.value = b[0];
      caixa.checked = !escolhaExp || escolhaExp.indexOf(b[0]) !== -1;
      rot.appendChild(caixa);
      rot.appendChild(doc.createTextNode(' ' + b[1]));
      li.appendChild(rot);
      listaExp.appendChild(li);
    });
    $('[data-exp-tabelas]').checked = estado.ind.tabelas;
    erroExp.hidden = true;
    modalExp.showModal();
    $('input', listaExp).focus();
  });
  $('[data-exp-todos]').addEventListener('click', function () { $$('input', listaExp).forEach(function (c) { c.checked = true; }); });
  $('[data-exp-nenhum]').addEventListener('click', function () { $$('input', listaExp).forEach(function (c) { c.checked = false; }); });
  $('[data-exp-cancelar]').addEventListener('click', function () { modalExp.close(); });

  formExp.addEventListener('submit', function (e) {
    e.preventDefault();
    var escolhidos = $$('input:checked', listaExp).map(function (c) { return c.value; });
    if (!escolhidos.length) {
      erroExp.textContent = 'Escolha pelo menos um gráfico.';
      erroExp.hidden = false;
      $('input', listaExp).focus();
      return;
    }
    escolhaExp = escolhidos;
    $$('[data-bloco]', indBlocos).forEach(function (b) {
      b.classList.toggle('is-fora-do-pdf', escolhidos.indexOf(b.getAttribute('data-bloco')) === -1);
    });
    indConteudo.classList.toggle('com-tabelas-pdf', $('[data-exp-tabelas]').checked);
    doc.body.classList.add('imprimindo-indicadores');
    modalExp.close();
    // Espera a janela fechar antes de abrir a impressão (onde fica o "Salvar como PDF").
    setTimeout(function () { window.print(); }, 80);
  });

  window.addEventListener('afterprint', function () {
    if (!doc.body.classList.contains('imprimindo-indicadores')) return;
    doc.body.classList.remove('imprimindo-indicadores');
    indConteudo.classList.remove('com-tabelas-pdf');
    $$('.is-fora-do-pdf', indBlocos).forEach(function (b) { b.classList.remove('is-fora-do-pdf'); });
  });

  // CSV com tudo o que a aba mostra (para planilha).
  $('[data-ind-csv]').addEventListener('click', function () {
    var d = estado.indDados;
    if (!d) return;
    var modo = agrupamento(d.serie.length);
    var grupos = agrupar(d.serie, modo);
    var L = [];
    L.push(['Indicadores GiroCred', fmtDia(d.de, true) + ' a ' + fmtDia(d.ate, true)]);
    L.push(['Período anterior', fmtDia(d.anterior_de, true) + ' a ' + fmtDia(d.anterior_ate, true)]);
    L.push(['Gerado em', fmtDataHora(d.gerado_em)]);
    L.push([]);
    L.push(['Indicador', 'No período', 'Período anterior']);
    KPIS.concat(['visitantes', 'valor_medio']).forEach(function (k) {
      var bruto = function (v) { return v === null || v === undefined ? '' : String(v).replace('.', ','); };
      L.push([METRICAS[k].nome + (METRICAS[k].formato === 'moeda' ? ' (R$)' : ''), bruto(d.totais[k]), bruto(d.anterior[k])]);
    });
    L.push([]);
    var campos = ['visitantes', 'pedidos', 'valor_total', 'aprovados', 'contratados', 'valor_contratado', 'negados', 'desistencias'];
    L.push(['Período (' + POR[modo] + ')'].concat(campos.map(function (k) { return METRICAS[k].nome + (METRICAS[k].formato === 'moeda' ? ' (R$)' : ''); })));
    grupos.forEach(function (g) {
      L.push([tituloGrupo(g.de, g.ate, modo)].concat(campos.map(function (k) { return valorGrupo(d.serie, g.indices, k); })));
    });
    function secao(titulo, itens) {
      L.push([]);
      L.push([titulo, 'Quantidade']);
      itens.forEach(function (x) { L.push([x.rotulo, x.quantidade]); });
    }
    secao('Funil do período', d.funil);
    secao('Etapa atual dos pedidos do período', d.situacao);
    secao('Renda declarada', d.por_faixa_renda);
    secao('Ocupação', d.por_ocupacao);
    secao('Valor pedido', d.por_valor);
    secao('Parcelas', d.por_parcelas);
    secao('Origem', d.por_origem);
    secao('Motivo da negativa', d.motivos_negativa);
    secao('Motivo da desistência', d.motivos_desistencia);
    L.push([]);
    var cab = ['Dia da semana'];
    for (var h = 0; h < 24; h++) cab.push(h + 'h');
    L.push(cab);
    d.horarios.dias.forEach(function (dia, i) { L.push([dia].concat(d.horarios.contagem[i])); });
    salvarCsv('indicadores-girocred-' + d.de + '-a-' + d.ate + '.csv', L);
  });

  /* ========================================================= RELATÓRIOS */

  var relForm = $('[data-rel-form]');
  var relDe = $('[data-rel-de]');
  var relAte = $('[data-rel-ate]');
  var relErro = $('[data-rel-erro]');
  var relDoc = $('[data-relatorio]');

  limitarCampoData(relDe);
  limitarCampoData(relAte);

  function definirPeriodo(atalho) {
    var hoje = new Date();
    var de = new Date(hoje), ate = new Date(hoje);
    if (atalho === '7' || atalho === '30' || atalho === '365') de.setDate(hoje.getDate() - Number(atalho) + 1);
    else if (atalho === 'mes') de = new Date(hoje.getFullYear(), hoje.getMonth(), 1);
    else if (atalho === 'mes-passado') {
      de = new Date(hoje.getFullYear(), hoje.getMonth() - 1, 1);
      ate = new Date(hoje.getFullYear(), hoje.getMonth(), 0);
    }
    relDe.value = isoDia(de);
    relAte.value = isoDia(ate);
  }
  $$('[data-rel-atalho]').forEach(function (b) {
    b.addEventListener('click', function () { definirPeriodo(b.getAttribute('data-rel-atalho')); gerarRelatorio(); });
  });
  relForm.addEventListener('submit', function (e) { e.preventDefault(); gerarRelatorio(); });

  function gerarRelatorio() {
    relErro.hidden = true;
    if (!relDe.value || !relAte.value) { relErro.textContent = 'Escolha as duas datas do período.'; relErro.hidden = false; relDe.focus(); return; }
    if (relDe.value > relAte.value) { relErro.textContent = 'A data inicial precisa vir antes da final.'; relErro.hidden = false; relDe.focus(); return; }
    if (relDe.value < limiteAntigo()) { relErro.textContent = 'Escolha datas dos últimos 2 anos.'; relErro.hidden = false; relDe.focus(); return; }
    var botao = $('[data-rel-gerar]');
    botao.disabled = true;
    relDoc.classList.add('is-carregando');
    api('GET', '/relatorio?de=' + encodeURIComponent(relDe.value) + '&ate=' + encodeURIComponent(relAte.value)).then(function (r) {
      estado.relatorio = r;
      montarRelatorio(r);
      relDoc.hidden = false;
      var t = $('#rel-doc-titulo');
      if (t) t.focus();
    }).catch(function (err) {
      if (err.message === 'sessao') return;
      relErro.textContent = err.message;
      relErro.hidden = false;
    }).then(function () { botao.disabled = false; relDoc.classList.remove('is-carregando'); });
  }

  function tabelaSimples(cabecalho, linhas, numericas) {
    var wrap = el('div', 'tabela-wrap');
    var tabela = el('table', 'tabela');
    var thead = el('thead');
    var trh = el('tr');
    cabecalho.forEach(function (c, i) {
      var th = el('th', numericas && numericas.indexOf(i) !== -1 ? 'num' : null, c);
      th.scope = 'col';
      trh.appendChild(th);
    });
    thead.appendChild(trh);
    tabela.appendChild(thead);
    var tbody = el('tbody');
    if (!linhas.length) {
      var tr = el('tr');
      var td = el('td', 'tabela-vazia', 'Nada no período.');
      td.colSpan = cabecalho.length;
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    linhas.forEach(function (l) {
      var tr = el('tr');
      l.forEach(function (v, i) { tr.appendChild(el('td', numericas && numericas.indexOf(i) !== -1 ? 'num' : null, v)); });
      tbody.appendChild(tr);
    });
    tabela.appendChild(tbody);
    wrap.appendChild(tabela);
    return wrap;
  }

  function secaoRelatorio(titulo, conteudo) {
    var s = el('section', 'rel-secao');
    s.appendChild(el('h3', null, titulo));
    // Tabela longa rola dentro da própria caixa: precisa receber o foco do teclado.
    var caixas = conteudo.classList.contains('tabela-wrap') ? [conteudo] : $$('.tabela-wrap', conteudo);
    caixas.forEach(function (w) {
      w.tabIndex = 0;
      w.setAttribute('role', 'region');
      w.setAttribute('aria-label', titulo);
    });
    s.appendChild(conteudo);
    return s;
  }

  function montarRelatorio(r) {
    limpar(relDoc);
    var t = r.totais;
    var topo = el('header', 'rel-topo');
    var h2 = el('h2', null, 'Relatório de pedidos: ' + fmtDia(r.de, true) + ' a ' + fmtDia(r.ate, true));
    h2.id = 'rel-doc-titulo';
    h2.tabIndex = -1;
    topo.appendChild(h2);
    topo.appendChild(el('p', 'rel-meta', 'Gerado em ' + fmtDataHora(r.gerado_em) + ' por ' + r.gerado_por +
      '. Sem nome, CPF nem contato: para ver um pedido, busque o protocolo no funil.'));
    var acoes = el('div', 'rel-acoes');
    var imprimir = el('button', 'btn btn-ghost btn-sm', 'Imprimir ou salvar em PDF');
    imprimir.type = 'button';
    imprimir.addEventListener('click', function () { window.print(); });
    var csv = el('button', 'btn btn-ghost btn-sm', 'Baixar planilha (CSV)');
    csv.type = 'button';
    csv.addEventListener('click', function () { baixarCsv(r); });
    acoes.appendChild(imprimir);
    acoes.appendChild(csv);
    topo.appendChild(acoes);
    relDoc.appendChild(topo);

    var resumoLista = el('ul', 'kpis kpis-relatorio');
    [['Pedidos de crédito', numero.format(t.pedidos)],
      ['Valor total pedido', moeda.format(t.valor_total)],
      ['Valor médio pedido', fmtValor(t.valor_medio, 'moeda')],
      ['Visitantes no site', numero.format(t.visitantes)],
      ['Pedidos a cada 100 visitantes', fmtValor(t.conversao, 'decimal')],
      ['Aprovadas', numero.format(t.aprovados)],
      ['Contratadas', numero.format(t.contratados)],
      ['Negadas', numero.format(t.negados)],
      ['Desistências', numero.format(t.desistencias)],
      ['Tempo médio até o 1º andamento', r.primeira_resposta_horas === null ? '—' : decimal1.format(r.primeira_resposta_horas) + ' h']
    ].forEach(function (k) {
      var li = el('li', 'kpi');
      li.appendChild(el('span', 'kpi-nome', k[0]));
      li.appendChild(el('span', 'kpi-valor', k[1]));
      resumoLista.appendChild(li);
    });
    relDoc.appendChild(secaoRelatorio('Resumo', resumoLista));

    relDoc.appendChild(secaoRelatorio('Dia a dia', tabelaSimples(
      ['Dia', 'Visitantes', 'Pedidos', 'Valor médio', 'Aprovadas', 'Contratadas', 'Negadas', 'Desistências'],
      r.serie.map(function (l) {
        return [fmtDia(l.dia, true), numero.format(l.visitantes), numero.format(l.pedidos), fmtValor(l.valor_medio, 'moeda'),
          numero.format(l.aprovados), numero.format(l.contratados), numero.format(l.negados), numero.format(l.desistencias)];
      }), [1, 2, 3, 4, 5, 6, 7])));

    var motivos = el('div', 'rel-colunas');
    motivos.appendChild(secaoRelatorio('Motivos das negativas', tabelaSimples(['Motivo', 'Pedidos'],
      r.motivos_negativa.map(function (m) { return [m.rotulo, numero.format(m.quantidade)]; }), [1])));
    motivos.appendChild(secaoRelatorio('Motivos das desistências', tabelaSimples(['Motivo', 'Pedidos'],
      r.motivos_desistencia.map(function (m) { return [m.rotulo, numero.format(m.quantidade)]; }), [1])));
    motivos.appendChild(secaoRelatorio('Pedidos por renda mensal', tabelaSimples(['Renda', 'Pedidos'],
      r.por_faixa_renda.map(function (m) { return [m.rotulo, numero.format(m.quantidade)]; }), [1])));
    motivos.appendChild(secaoRelatorio('Pedidos por ocupação', tabelaSimples(['Ocupação', 'Pedidos'],
      r.por_ocupacao.map(function (m) { return [m.rotulo, numero.format(m.quantidade)]; }), [1])));
    relDoc.appendChild(motivos);

    if (r.por_parceiro.some(function (o) { return o.parceiro; })) {
      relDoc.appendChild(secaoRelatorio('Pedidos por origem', tabelaSimples(['Origem', 'Pedidos', 'Contratados (etapa atual)'],
        r.por_parceiro.map(function (o) {
          return [o.parceiro || 'Direto no site', numero.format(o.pedidos), numero.format(o.contratados)];
        }), [1, 2])));
    }

    relDoc.appendChild(secaoRelatorio('Pedidos recebidos no período (' + r.pedidos.length + ')', tabelaSimples(
      ['Protocolo', 'Recebido em', 'Valor', 'Parcelas', 'Renda', 'Ocupação', 'Etapa atual', 'Motivo', 'Indicação'],
      r.pedidos.map(function (p) {
        return [p.protocolo + (p.dados_excluidos ? ' (dados excluídos)' : ''), fmtDataHora(p.criado_em), moeda.format(p.valor),
          String(p.parcelas), rotulo('faixas', p.faixa_renda), rotulo('ocupacoes', p.ocupacao),
          rotulo('status', p.status), rotuloMotivo(p.status, p.motivo) || '—', p.parceiro || '—'];
      }), [2, 3])));
  }

  function baixarCsv(r) {
    function celula(v) {
      var s = v === null || v === undefined ? '' : String(v);
      // Evita que o Excel trate o texto como fórmula (injeção de CSV).
      if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
      return /[";\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    }
    var linhas = [];
    function add(l) { linhas.push(l.map(celula).join(';')); }
    var t = r.totais;
    add(['Relatório de pedidos GiroCred', fmtDia(r.de, true) + ' a ' + fmtDia(r.ate, true)]);
    add(['Gerado em', fmtDataHora(r.gerado_em), 'por', r.gerado_por]);
    add([]);
    add(['Resumo']);
    add(['Pedidos', t.pedidos]); add(['Valor total pedido (R$)', t.valor_total]); add(['Valor médio pedido (R$)', t.valor_medio]);
    add(['Visitantes', t.visitantes]); add(['Pedidos a cada 100 visitantes', t.conversao === null ? '' : String(t.conversao).replace('.', ',')]);
    add(['Aprovadas', t.aprovados]); add(['Contratadas', t.contratados]); add(['Negadas', t.negados]); add(['Desistências', t.desistencias]);
    add([]);
    add(['Dia', 'Visitantes', 'Pedidos', 'Valor médio (R$)', 'Aprovadas', 'Contratadas', 'Negadas', 'Desistências']);
    r.serie.forEach(function (l) {
      add([fmtDia(l.dia, true), l.visitantes, l.pedidos, l.valor_medio, l.aprovados, l.contratados, l.negados, l.desistencias]);
    });
    add([]);
    add(['Motivo da negativa', 'Pedidos']);
    r.motivos_negativa.forEach(function (m) { add([m.rotulo, m.quantidade]); });
    add([]);
    add(['Motivo da desistência', 'Pedidos']);
    r.motivos_desistencia.forEach(function (m) { add([m.rotulo, m.quantidade]); });
    add([]);
    add(['Origem', 'Pedidos', 'Contratados (etapa atual)']);
    r.por_parceiro.forEach(function (o) { add([o.parceiro || 'Direto no site', o.pedidos, o.contratados]); });
    add([]);
    add(['Protocolo', 'Recebido em', 'Valor (R$)', 'Parcelas', 'Renda', 'Ocupação', 'Etapa atual', 'Motivo', 'Dados excluídos', 'Indicação']);
    r.pedidos.forEach(function (p) {
      add([p.protocolo, fmtDataHora(p.criado_em), p.valor, p.parcelas, rotulo('faixas', p.faixa_renda), rotulo('ocupacoes', p.ocupacao),
        rotulo('status', p.status), rotuloMotivo(p.status, p.motivo), p.dados_excluidos ? 'Sim' : 'Não', p.parceiro || '']);
    });
    var blob = new Blob(['﻿' + linhas.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = el('a');
    a.href = url;
    a.download = 'relatorio-girocred-' + r.de + '-a-' + r.ate + '.csv';
    doc.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }

  /* ========================================================== TITULARES */

  var titLista = $('[data-tit-lista]');
  var modalResp = $('[data-resposta-modal]');
  var respId = null;
  var titDados = null;
  var filtroTitulares = criarFiltroDatas($('[data-filtro-datas="titulares"]'), {
    nome: 'titulares', rotulo: 'Pedidos feitos', qualquer: 'Em qualquer data',
    aoMudar: function () { if (titDados) renderizarTitulares(); }
  });

  function atualizarContadorTitulares(n) {
    var c = $('[data-contador-titulares]');
    c.hidden = !n;
    c.textContent = n ? String(n) : '';
    c.setAttribute('aria-label', n ? n + ' pendentes' : '');
  }

  function carregarTitulares() {
    return api('GET', '/titulares').then(function (d) {
      var abertas = d.solicitacoes.filter(function (s) { return s.estado === 'aberta' || s.estado === 'sem_correspondencia'; });
      atualizarContadorTitulares(abertas.length);
      $('[data-tit-resumo]').textContent = abertas.length
        ? plural(abertas.length, 'pedido esperando resposta', 'pedidos esperando resposta') + '.'
        : 'Nenhum pedido esperando resposta.';
      titDados = d.solicitacoes;
      renderizarTitulares();
    }).catch(falhou);
  }

  function renderizarTitulares() {
    var lista = titDados.filter(function (s) { return filtroTitulares.contem(s.criada_em); });
    limpar(titLista);
    if (!lista.length) {
      titLista.appendChild(el('li', 'tit-vazio', titDados.length ? 'Nenhum pedido de titular nesse período.' : 'Nenhum pedido de titular ainda.'));
    }
    lista.forEach(function (s) { titLista.appendChild(itemTitular(s)); });
  }

  function itemTitular(s) {
    var li = el('li', 'tit-item');
    li.setAttribute('data-estado', s.estado);
    var topo = el('div', 'tit-topo');
    topo.appendChild(el('strong', 'tit-protocolo', s.protocolo));
    topo.appendChild(el('span', 'tit-tipo', s.tipo_rotulo));
    var est = el('span', 'tit-estado', s.estado_rotulo);
    topo.appendChild(est);
    if (s.dias_restantes !== null && s.dias_restantes !== undefined) {
      var prazo = el('span', 'tit-prazo', s.dias_restantes < 0 ? 'Prazo vencido há ' + plural(-s.dias_restantes, 'dia', 'dias')
        : s.dias_restantes === 0 ? 'Prazo vence hoje' : 'Prazo: ' + plural(s.dias_restantes, 'dia', 'dias'));
      if (s.dias_restantes <= 3) prazo.classList.add('is-urgente');
      topo.appendChild(prazo);
    }
    li.appendChild(topo);

    var dl = el('dl', 'tit-dados');
    function linha(nome, valor) {
      var div = el('div');
      div.appendChild(el('dt', null, nome));
      var dd = el('dd');
      if (valor instanceof Node) dd.appendChild(valor); else dd.textContent = valor;
      div.appendChild(dd);
      dl.appendChild(div);
    }
    linha('Recebido em', fmtDataHora(s.criada_em));
    linha('E-mail informado', s.email || '—');
    var manuais = s.contatos_manuais || 0;
    linha('CPF e e-mail', s.confere
      ? (s.pedidos.length ? 'Batem com um pedido' : 'Batem com um contato cadastrado à mão')
      : (s.pedidos.length ? 'O CPF tem pedido, mas o e-mail é outro'
        : manuais ? 'O CPF está nos contatos cadastrados à mão, mas o e-mail é outro' : 'CPF sem pedido ativo'));
    if (manuais) linha('Contatos', 'Este CPF está na aba Contatos como cadastro manual (sem pedido pelo site).');
    if (s.pedidos.length) {
      var protos = el('span', 'tit-pedidos');
      s.pedidos.forEach(function (p) {
        var b = el('button', 'btn-link', p);
        b.type = 'button';
        b.addEventListener('click', function () { irParaProtocolo(p); });
        protos.appendChild(b);
      });
      linha('Pedidos com este CPF', protos);
    }
    if (s.detalhe) linha('Pedido', s.detalhe);
    if (s.resposta) linha('Resposta', s.resposta + ' (' + (s.concluida_por || '—') + ', ' + fmtDataHora(s.concluida_em) + ')');
    else if (s.concluida_em) linha('Concluído em', fmtDataHora(s.concluida_em) + ' (automático)');
    li.appendChild(dl);

    if (s.estado === 'aberta' || s.estado === 'sem_correspondencia') {
      var b = el('button', 'btn btn-ghost btn-sm', 'Registrar resposta');
      b.type = 'button';
      b.addEventListener('click', function () {
        respId = s.id;
        $('[data-resp-texto]').textContent = s.protocolo + ': ' + s.tipo_rotulo + '. Registre o que foi feito e o que foi respondido ao titular. Esse texto fica guardado como prova do atendimento.';
        $('[data-resp-campo]').value = '';
        $('[data-resp-erro]').hidden = true;
        modalResp.showModal();
        $('[data-resp-campo]').focus();
      });
      li.appendChild(b);
    }
    return li;
  }

  function irParaProtocolo(protocolo) {
    var busca = $('[data-busca]');
    busca.value = protocolo;
    estado.busca = protocolo.toLowerCase();
    trocarVista('funil');
  }

  $('[data-resposta-form]').addEventListener('submit', function (e) {
    e.preventDefault();
    var texto = $('[data-resp-campo]').value.trim();
    var erro = $('[data-resp-erro]');
    if (texto.length < 3) { erro.textContent = 'Descreva a resposta.'; erro.hidden = false; return; }
    api('POST', '/titulares/' + encodeURIComponent(respId) + '/concluir', { resposta: texto }).then(function () {
      modalResp.close();
      avisar('Pedido concluído e registrado.');
      carregarTitulares();
    }).catch(function (err) { if (err.message !== 'sessao') { erro.textContent = err.message; erro.hidden = false; } });
  });
  $('[data-resp-cancelar]').addEventListener('click', function () { modalResp.close(); });

  /* ============================================================= EQUIPE */

  var modalConv = $('[data-convite-modal]');
  var formConv = $('[data-convite-form]');
  var prontoConv = $('[data-convite-pronto]');
  var erroConv = $('[data-conv-erro]');
  var convAlvo = null;     // null = convite novo; senão, a pessoa que vai refazer o acesso

  function carregarEquipe() {
    return api('GET', '/equipe').then(function (d) {
      var email = $('[data-eq-email]');
      if (estado.email && estado.email.avisos_para.length) {
        email.textContent = 'Avisos de pedido novo vão para ' + estado.email.avisos_para.join(', ') + '.';
      } else if (estado.email && !estado.email.ativo) {
        email.textContent = 'O e-mail não está configurado: os convites saem só por link (copie ou mande pelo WhatsApp).';
      } else {
        email.textContent = 'Convide quem vai usar o CRM. Cada pessoa tem o próprio usuário, senha e código.';
      }
      var pessoas = limpar($('[data-eq-pessoas]'));
      d.usuarios.forEach(function (u) { pessoas.appendChild(linhaPessoa(u, d.eu)); });
      var convites = limpar($('[data-eq-convites]'));
      if (!d.convites.length) {
        var tr = el('tr');
        var td = el('td', 'tabela-vazia', 'Nenhum convite nos últimos 30 dias.');
        td.colSpan = 5;
        tr.appendChild(td);
        convites.appendChild(tr);
      }
      d.convites.forEach(function (c) { convites.appendChild(linhaConvite(c)); });
    }).catch(falhou);
  }

  function linhaPessoa(u, eu) {
    var tr = el('tr');
    var tdU = el('td');
    tdU.appendChild(el('span', 'cont-nome', u.usuario));
    if (u.id === eu) tdU.appendChild(el('span', 'cont-sub', 'Você'));
    tr.appendChild(tdU);
    tr.appendChild(el('td', null, u.papel_rotulo));
    var sit = el('span', 'situacao', !u.ativo ? 'Desativado' : u.bloqueado ? 'Bloqueado por tentativas' : 'Ativo');
    sit.setAttribute('data-situacao', !u.ativo ? 'off' : u.bloqueado ? 'alerta' : 'ok');
    var tdS = el('td');
    tdS.appendChild(sit);
    tr.appendChild(tdS);
    tr.appendChild(el('td', null, u.ultimo_login_em ? fmtDataHora(u.ultimo_login_em) : 'Ainda não entrou'));
    var tdA = el('td', 'eq-acoes');
    if (u.ativo) {
      var red = el('button', 'btn btn-ghost btn-sm', 'Refazer acesso');
      red.type = 'button';
      red.setAttribute('aria-label', 'Refazer acesso de ' + u.usuario);
      red.addEventListener('click', function () { abrirConvite(u); });
      tdA.appendChild(red);
    }
    if (u.id !== eu) {
      var tog = el('button', 'btn btn-ghost btn-sm', u.ativo ? 'Desativar' : 'Reativar');
      tog.type = 'button';
      tog.setAttribute('aria-label', (u.ativo ? 'Desativar ' : 'Reativar ') + u.usuario);
      tog.addEventListener('click', function () {
        var acao = u.ativo ? 'desativar' : 'reativar';
        var pergunta = u.ativo
          ? confirmar('Desativar ' + u.usuario + '?', 'A pessoa sai do CRM na hora e não consegue mais entrar. Dá para reativar depois.', 'Desativar')
          : confirmar('Reativar ' + u.usuario + '?', 'A pessoa volta a entrar com a mesma senha e o mesmo código.', 'Reativar');
        pergunta.then(function (ok) {
          if (!ok) return;
          api('POST', '/equipe/' + u.id + '/' + acao).then(function () {
            avisar(u.usuario + (u.ativo ? ' foi desativado.' : ' foi reativado.'));
            carregarEquipe();
          }).catch(falhou);
        });
      });
      tdA.appendChild(tog);
    }
    tr.appendChild(tdA);
    return tr;
  }

  var ESTADOS_CONVITE = { pendente: 'Pendente', usado: 'Usado', cancelado: 'Cancelado', vencido: 'Vencido' };

  function linhaConvite(c) {
    var tr = el('tr');
    var tdU = el('td');
    tdU.appendChild(el('span', 'cont-nome', c.usuario));
    tdU.appendChild(el('span', 'cont-sub', c.papel_rotulo));
    tr.appendChild(tdU);
    tr.appendChild(el('td', null, c.tipo_rotulo));
    var tdS = el('td');
    var sit = el('span', 'situacao', ESTADOS_CONVITE[c.estado] + (c.estado === 'pendente' ? ' até ' + fmtDataHora(c.expira_em) : ''));
    sit.setAttribute('data-situacao', c.estado === 'pendente' ? 'alerta' : c.estado === 'usado' ? 'ok' : 'off');
    tdS.appendChild(sit);
    tr.appendChild(tdS);
    tr.appendChild(el('td', null, (c.criado_por || '—') + ', ' + fmtDataHora(c.criado_em)));
    var tdA = el('td', 'eq-acoes');
    if (c.estado === 'pendente') {
      var b = el('button', 'btn btn-ghost btn-sm', 'Cancelar');
      b.type = 'button';
      b.setAttribute('aria-label', 'Cancelar convite de ' + c.usuario);
      b.addEventListener('click', function () {
        confirmar('Cancelar o convite de ' + c.usuario + '?', 'O link para de funcionar na hora.', 'Cancelar convite').then(function (ok) {
          if (!ok) return;
          api('POST', '/convites/' + encodeURIComponent(c.id) + '/cancelar').then(function () {
            avisar('Convite cancelado.');
            carregarEquipe();
          }).catch(falhou);
        });
      });
      tdA.appendChild(b);
    }
    tr.appendChild(tdA);
    return tr;
  }

  function abrirConvite(alvo) {
    convAlvo = alvo || null;
    formConv.hidden = false;
    prontoConv.hidden = true;
    erroConv.hidden = true;
    formConv.reset();
    $$('[data-conv-so-novo]', formConv).forEach(function (n) { n.hidden = !!convAlvo; });
    $('[data-conv-titulo]').textContent = convAlvo ? 'Refazer o acesso de ' + convAlvo.usuario : 'Convidar pessoa';
    $('[data-conv-texto]').textContent = convAlvo
      ? 'Gera um link para ' + convAlvo.usuario + ' criar uma senha nova e cadastrar o código de 2 fatores de novo (por exemplo, quando trocou de celular). A senha e o código atuais param de valer quando o link for usado.'
      : 'A pessoa recebe um link para criar a própria senha e ativar o código de 2 fatores. O link vale uma vez e expira no prazo que você escolher.';
    $('[data-conv-criar]').textContent = convAlvo ? 'Gerar link' : 'Criar convite';
    var email = $('[data-conv-email]');
    var dica = $('[data-conv-email-dica]');
    email.disabled = !!(estado.email && !estado.email.ativo);
    dica.textContent = email.disabled ? 'O e-mail do sistema não está configurado: use o link.' : 'Se preencher, o link também vai por e-mail.';
    modalConv.showModal();
    (convAlvo ? $('[data-conv-validade]') : $('[data-conv-usuario]')).focus();
  }
  $('[data-convidar]').addEventListener('click', function () { abrirConvite(null); });
  $('[data-conv-cancelar]').addEventListener('click', function () { modalConv.close(); });
  $('[data-pronto-fechar]').addEventListener('click', function () { modalConv.close(); });
  modalConv.addEventListener('close', function () {
    $('[data-pronto-link]').value = '';         // o link some da tela ao fechar
    if (estado.vista === 'equipe') carregarEquipe();
  });

  formConv.addEventListener('submit', function (e) {
    e.preventDefault();
    erroConv.hidden = true;
    var email = $('[data-conv-email]').value.trim();
    var corpo = { validade_horas: Number($('[data-conv-validade]').value) };
    if (email) corpo.email = email;
    var caminho;
    if (convAlvo) {
      caminho = '/equipe/' + convAlvo.id + '/redefinir';
    } else {
      var usuario = $('[data-conv-usuario]').value.trim().toLowerCase();
      if (!/^[a-z0-9._-]{3,40}$/.test(usuario)) {
        erroConv.textContent = 'Usuário inválido: use 3 a 40 caracteres entre letras minúsculas, números, ponto, hífen ou sublinhado.';
        erroConv.hidden = false;
        $('[data-conv-usuario]').focus();
        return;
      }
      corpo.usuario = usuario;
      corpo.papel = (formConv.querySelector('input[name="conv-papel"]:checked') || {}).value || 'analista';
      caminho = '/convites';
    }
    var botao = $('[data-conv-criar]');
    botao.disabled = true;
    api('POST', caminho, corpo).then(function (r) { mostrarConvitePronto(r); }).catch(function (err) {
      if (err.message === 'sessao') return;
      erroConv.textContent = err.status === 422 && !err.message ? 'Confira os dados.' : err.message;
      erroConv.hidden = false;
    }).then(function () { botao.disabled = false; });
  });

  function mostrarConvitePronto(r) {
    formConv.hidden = true;
    prontoConv.hidden = false;
    $('[data-pronto-titulo]').textContent = convAlvo ? 'Link para ' + r.usuario + ' refazer o acesso' : 'Convite criado para ' + r.usuario;
    $('[data-pronto-texto]').textContent = 'Vale até ' + fmtDataHora(r.expira_em) + ' e funciona uma vez. Mande só para a própria pessoa.';
    var campoLink = $('[data-pronto-link]');
    campoLink.value = r.link;
    var mensagem = (convAlvo ? 'Link para você refazer sua senha e o código do CRM GiroCred (usuário ' : 'Seu convite para o CRM GiroCred (usuário ') +
      r.usuario + '). Vale até ' + fmtDataHora(r.expira_em) + ': ' + r.link;
    $('[data-whatsapp]').href = 'https://wa.me/?text=' + encodeURIComponent(mensagem);
    $('[data-pronto-email]').textContent = r.email_enviado ? 'Também enviamos o link por e-mail.' :
      ($('[data-conv-email]').value.trim() ? 'Não foi possível enviar o e-mail: copie o link e mande por outro canal.' : '');
    $('[data-pronto-titulo]').focus();
  }

  function copiar(campo, mensagem) {
    function feito() { avisar(mensagem); }
    function manual() { campo.select(); avisar('Selecionei o texto: use Ctrl+C para copiar.'); }
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(campo.value).then(feito, manual);
    } else {
      campo.select();
      try { if (doc.execCommand('copy')) feito(); else manual(); } catch (e) { manual(); }
    }
  }

  $('[data-copiar-link]').addEventListener('click', function () {
    copiar($('[data-pronto-link]'), 'Link copiado. Cole na conversa com a pessoa.');
  });

  /* ========================================================== PARCEIROS */

  var parLinhas = $('[data-par-linhas]');
  var modalPar = $('[data-parceiro-modal]');
  var formPar = $('[data-parceiro-form]');
  var prontoPar = $('[data-parceiro-pronto]');
  var erroPar = $('[data-par-erro]');
  var nomePar = $('[data-par-nome]');
  var filtroParceiros = criarFiltroDatas($('[data-filtro-datas="parceiros"]'), {
    nome: 'parceiros', rotulo: 'Números de', qualquer: null, padrao: '30',
    atalhos: [['7', 'Últimos 7 dias'], ['30', 'Últimos 30 dias'], ['90', 'Últimos 90 dias'], ['365', 'Últimos 12 meses']],
    aoMudar: function () { carregarParceiros(); }
  });

  function carregarParceiros() {
    return api('GET', '/parceiros?' + filtroParceiros.consulta()).then(function (d) {
      estado.textoBotao = d.texto_botao;
      var ativos = d.parceiros.filter(function (p) { return p.ativo; }).length;
      $('[data-par-resumo]').textContent = d.parceiros.length
        ? plural(ativos, 'parceiro ativo', 'parceiros ativos') + '. De ' + fmtDia(d.de, true) + ' a ' + fmtDia(d.ate, true) + ': ' +
          plural(d.totais.pedidos, 'pedido indicado', 'pedidos indicados') + ' e ' +
          plural(d.totais.contratados, 'contrato fechado', 'contratos fechados') + '.'
        : 'Nenhum parceiro cadastrado ainda.';
      limpar(parLinhas);
      if (!d.parceiros.length) {
        var tr = el('tr');
        var td = el('td', 'tabela-vazia', 'Cadastre o primeiro parceiro para gerar o link e o botão dele.');
        td.colSpan = 7;
        tr.appendChild(td);
        parLinhas.appendChild(tr);
      }
      d.parceiros.forEach(function (p) { parLinhas.appendChild(linhaParceiro(p)); });
    }).catch(falhou);
  }

  function linhaParceiro(p) {
    var tr = el('tr');
    var tdN = el('td');
    tdN.appendChild(el('span', 'cont-nome', p.nome));
    var sub = el('span', 'cont-sub', 'Código ');
    sub.appendChild(el('code', 'codigo-curto', p.codigo));
    sub.appendChild(doc.createTextNode(', desde ' + fmtData(p.criado_em)));
    tdN.appendChild(sub);
    tr.appendChild(tdN);
    var tdS = el('td');
    var sit = el('span', 'situacao', p.ativo ? 'Ativo' : 'Desativado');
    sit.setAttribute('data-situacao', p.ativo ? 'ok' : 'off');
    tdS.appendChild(sit);
    tr.appendChild(tdS);
    [p.pessoas, p.pedidos, p.aprovados, p.contratados].forEach(function (v) { tr.appendChild(el('td', 'num', numero.format(v))); });
    var tdA = el('td', 'eq-acoes');
    var ver = el('button', 'btn btn-ghost btn-sm', 'Link e botão');
    ver.type = 'button';
    ver.setAttribute('aria-label', 'Link e botão de ' + p.nome);
    ver.addEventListener('click', function () { abrirParceiro(p); });
    tdA.appendChild(ver);
    var tog = el('button', 'btn btn-ghost btn-sm', p.ativo ? 'Desativar' : 'Reativar');
    tog.type = 'button';
    tog.setAttribute('aria-label', (p.ativo ? 'Desativar ' : 'Reativar ') + p.nome);
    tog.addEventListener('click', function () {
      var acao = p.ativo ? 'desativar' : 'reativar';
      var pergunta = p.ativo
        ? confirmar('Desativar ' + p.nome + '?', 'O botão continua levando ao formulário, mas os pedidos deixam de chegar marcados como indicação deste parceiro. Dá para reativar depois.', 'Desativar')
        : confirmar('Reativar ' + p.nome + '?', 'O mesmo link volta a marcar os pedidos como indicação deste parceiro.', 'Reativar');
      pergunta.then(function (ok) {
        if (!ok) return;
        api('POST', '/parceiros/' + p.id + '/' + acao).then(function () {
          avisar(p.nome + (p.ativo ? ' foi desativado.' : ' foi reativado.'));
          carregarParceiros();
        }).catch(falhou);
      });
    });
    tdA.appendChild(tog);
    tr.appendChild(tdA);
    return tr;
  }

  function mostrarParceiro(p, novo) {
    formPar.hidden = true;
    prontoPar.hidden = false;
    $('[data-par-pronto-titulo]').textContent = (novo ? 'Parceiro criado: ' : 'Link de ') + p.nome;
    $('[data-par-pronto-texto]').textContent = p.ativo
      ? 'Mande o link ou o botão pronto para quem cuida do site do parceiro.'
      : 'Este parceiro está desativado: o link leva ao formulário, mas não marca a indicação.';
    $('[data-par-link]').value = p.link;
    $('[data-par-botao]').value = p.botao;
    var texto = estado.textoBotao || 'Fazer cotação na GiroCred';
    $('[data-par-previa]').textContent = texto;
    var mensagem = 'Olá! Este é o link de parceiro da GiroCred para ' + p.nome + ': ' + p.link + '\n\n' +
      'Coloque num botão do seu site com o texto "' + texto + '". Quem clicar vai direto para o formulário de cotação.\n\n' +
      'Importante: no botão e nos anúncios, não prometa aprovação nem diga que o crédito sai sem consulta ao SPC ou à Serasa.';
    $('[data-par-whatsapp]').href = 'https://wa.me/?text=' + encodeURIComponent(mensagem);
    $('[data-par-pronto-titulo]').focus();
  }

  function abrirParceiro(p) {
    modalPar.showModal();
    mostrarParceiro(p, false);
  }

  $('[data-par-novo]').addEventListener('click', function () {
    formPar.reset();
    formPar.hidden = false;
    prontoPar.hidden = true;
    erroPar.hidden = true;
    nomePar.removeAttribute('aria-invalid');
    modalPar.showModal();
    nomePar.focus();
  });

  formPar.addEventListener('submit', function (e) {
    e.preventDefault();
    var nome = nomePar.value.replace(/\s+/g, ' ').trim();
    if (nome.length < 2) {
      erroPar.textContent = 'Escreva o nome do parceiro.';
      erroPar.hidden = false;
      nomePar.setAttribute('aria-invalid', 'true');
      nomePar.focus();
      return;
    }
    var botao = $('[data-par-criar]');
    botao.disabled = true;
    api('POST', '/parceiros', { nome: nome }).then(function (p) {
      nomePar.removeAttribute('aria-invalid');
      mostrarParceiro(p, true);
      carregarParceiros();
    }).catch(function (err) {
      if (err.message === 'sessao') return;
      erroPar.textContent = err.status === 422 ? 'Use só letras, números e pontuação simples no nome.' : err.message;
      erroPar.hidden = false;
      nomePar.setAttribute('aria-invalid', 'true');
      nomePar.focus();
    }).then(function () { botao.disabled = false; });
  });

  $('[data-par-cancelar]').addEventListener('click', function () { modalPar.close(); });
  $('[data-par-fechar]').addEventListener('click', function () { modalPar.close(); });
  $('[data-par-copiar-link]').addEventListener('click', function () {
    copiar($('[data-par-link]'), 'Link copiado. Mande para o parceiro.');
  });
  $('[data-par-copiar-botao]').addEventListener('click', function () {
    copiar($('[data-par-botao]'), 'Botão copiado. O parceiro cola o código no site dele.');
  });

  /* ========================================================== AUDITORIA */

  var ACOES = {
    lead_recebido: 'Pedido recebido pelo site', listar_leads: 'Abriu o funil', ver_lead: 'Abriu a ficha',
    revelar_cpf: 'Viu o CPF completo', mudar_status: 'Mudou a etapa', adicionar_nota: 'Escreveu nota',
    registrar_consulta_scr: 'Registrou consulta ao SCR', anonimizar_lead: 'Excluiu dados pessoais',
    corrigir_dados: 'Corrigiu dado a pedido do cliente', listar_contatos: 'Abriu os contatos',
    gerar_relatorio: 'Gerou relatório', ver_titulares: 'Abriu os pedidos de titulares',
    titular_solicitou: 'Titular fez um pedido pelo site', titular_copia_entregue: 'Titular abriu a cópia dos dados',
    titular_parou_ofertas: 'Titular pediu para parar ofertas', titular_respondido: 'Respondeu pedido de titular',
    convite_criado: 'Criou convite', redefinicao_criada: 'Liberou refazer acesso', convite_aceito: 'Aceitou convite',
    acesso_redefinido: 'Refez senha e código', convite_cancelado: 'Cancelou convite', convite_bloqueado: 'Convite cancelado por códigos errados',
    admin_reativado: 'Reativou usuário',
    login_ok: 'Entrou', login_falha: 'Tentativa de login recusada', login_limite_ip: 'Login bloqueado por excesso de tentativas',
    conta_bloqueada: 'Conta bloqueada', logout: 'Saiu', sessao_recusada_navegador: 'Sessão recusada (outro navegador)',
    ver_auditoria: 'Abriu a auditoria', expurgo: 'Expurgo automático', admin_criado: 'Usuário criado',
    admin_desativado: 'Usuário desativado', '2fa_redefinido': '2 fatores redefinido', sessoes_encerradas: 'Sessões encerradas',
    chave_rotacionada: 'Chave de criptografia trocada',
    parceiro_criado: 'Criou parceiro', parceiro_desativado: 'Desativou parceiro', parceiro_reativado: 'Reativou parceiro',
    contato_manual_criado: 'Cadastrou contato à mão', contato_manual_contatado: 'Marcou contato como feito',
    contato_manual_reaberto: 'Desmarcou contato feito', contato_manual_excluido: 'Excluiu contato cadastrado à mão',
    contato_manual_divergente: 'CPF igual a contato, dados diferentes',
    contato_manual_virou_pedido: 'Contato cadastrado virou pedido'
  };

  var filtroAuditoria = criarFiltroDatas($('[data-filtro-datas="auditoria"]'), {
    nome: 'auditoria', rotulo: 'Registros', qualquer: 'Os mais recentes',
    atalhos: [['hoje', 'De hoje'], ['7', 'Dos últimos 7 dias'], ['30', 'Dos últimos 30 dias'], ['90', 'Dos últimos 90 dias']],
    aoMudar: function () { carregarAuditoria(); }
  });

  function carregarAuditoria() {
    var consulta = filtroAuditoria.consulta();
    api('GET', '/auditoria' + (consulta ? '?' + consulta : '')).then(function (d) {
      var status = limpar($('[data-aud-status]'));
      var s = el('span', d.integra ? 'aud-ok' : 'aud-falha',
        d.integra ? 'Trilha íntegra.' : 'Atenção: a trilha foi alterada a partir do registro ' + d.quebra_em + '.');
      status.appendChild(s);
      var n = numero.format(d.registros.length);
      status.appendChild(doc.createTextNode(' ' + (d.periodo
        ? (d.registros.length ? 'Mostrando ' + n + (d.registros.length === 1 ? ' registro' : ' registros') + ' de ' + fmtDia(d.periodo.de, true) + ' a ' + fmtDia(d.periodo.ate, true) + '.' : 'Nenhum registro de ' + fmtDia(d.periodo.de, true) + ' a ' + fmtDia(d.periodo.ate, true) + '.') +
          (d.mais ? ' Há mais registros nesse período: escolha um período menor para ver os mais antigos.' : '')
        : 'Mostrando os ' + n + ' registros mais recentes.')));
      var corpo = limpar($('[data-aud-linhas]'));
      d.registros.forEach(function (r) {
        var tr = el('tr');
        [fmtDataHora(r.em), r.usuario || '—', ACOES[r.acao] || r.acao, r.protocolo || '—', r.detalhe || '—'].forEach(function (v) {
          tr.appendChild(el('td', null, v));
        });
        corpo.appendChild(tr);
      });
    }).catch(falhou);
  }

  /* ------------------------------------------------------------- vistas */

  var COM_BUSCA = { funil: true, contatos: true };

  function trocarVista(alvo) {
    estado.vista = alvo;
    $$('[data-vista]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-vista') === alvo)); });
    $$('[data-vista-painel]').forEach(function (p) { p.hidden = p.getAttribute('data-vista-painel') !== alvo; });
    $('[data-busca-wrap]').hidden = !COM_BUSCA[alvo];
    if (alvo === 'funil') carregarLeads().catch(function () {});
    else if (alvo === 'contatos') carregarContatos();
    else if (alvo === 'indicadores') carregarIndicadores();
    else if (alvo === 'relatorios') { if (!relDe.value) definirPeriodo('30'); }
    else if (alvo === 'titulares') carregarTitulares();
    else if (alvo === 'parceiros') carregarParceiros();
    else if (alvo === 'equipe') carregarEquipe();
    else if (alvo === 'auditoria') carregarAuditoria();
  }

  $$('[data-vista]').forEach(function (botao) {
    botao.addEventListener('click', function () { trocarVista(botao.getAttribute('data-vista')); });
  });

  /* -------------------------------------------------------------- busca */

  var busca = $('[data-busca]');
  busca.addEventListener('input', function () {
    estado.busca = busca.value.trim().toLowerCase();
    if (!estado.rotulos) return;
    if (estado.vista === 'funil') renderizarQuadro();
    else if (estado.vista === 'contatos') renderizarContatos();
  });

  /* ---------------------------------------------------------------- sair */

  function sair() {
    requisicao(BASE + '/sair', 'POST').catch(function () {}).then(function () { window.location.reload(); });
  }
  $('[data-sair]').addEventListener('click', sair);

  // Sai sozinho depois de um tempo parado (o servidor também derruba a sessão).
  var ultimaAtividade = Date.now();
  ['pointerdown', 'keydown', 'scroll'].forEach(function (ev) {
    doc.addEventListener(ev, function () { ultimaAtividade = Date.now(); }, { passive: true });
  });
  setInterval(function () {
    if (Date.now() - ultimaAtividade > estado.inatividadeMin * 60000) sair();
  }, 30000);

  setInterval(verificarNovidades, 15000);
  doc.addEventListener('visibilitychange', function () { if (!doc.hidden) verificarNovidades(); });
  window.addEventListener('focus', verificarNovidades);

  /* ------------------------------------------------------------- início */

  api('GET', '/sessao').then(function (s) {
    estado.rotulos = s.rotulos;
    estado.papel = s.papel;
    estado.inatividadeMin = s.inatividade_min;
    estado.email = s.email;
    estado.site = s.site;
    $('[data-papel]').textContent = s.papel_rotulo;
    if (s.papel === 'admin') {
      $('[data-vista="auditoria"]').hidden = false;
      $('[data-vista="equipe"]').hidden = false;
      $('[data-vista="parceiros"]').hidden = false;
    }
    atualizarContadorTitulares(s.titulares_pendentes);
    return carregarLeads();
  }).catch(function (err) { if (err.message !== 'sessao') avisar('Não foi possível carregar os pedidos.', true); });
})();
