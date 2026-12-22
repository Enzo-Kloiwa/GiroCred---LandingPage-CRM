/* GiroCred — página "Seus dados" (direitos do titular, LGPD art. 18).
 *
 * O link enviado por e-mail traz o segredo depois do "#": essa parte não vai ao servidor ao
 * abrir a página. O script lê o segredo, tira-o da barra de endereço e o manda só no corpo do
 * POST. Nada fica guardado no navegador.
 */
(function () {
  'use strict';

  var doc = document;
  var segredo = '';
  var achado = /(?:^#|&)t=([A-Za-z0-9_-]{20,100})/.exec(window.location.hash || '');
  if (achado) segredo = achado[1];
  if (window.location.hash && window.history && window.history.replaceState) {
    window.history.replaceState(null, '', window.location.pathname);
  }
  window.addEventListener('hashchange', function () { window.location.reload(); });

  function $(sel, ctx) { return (ctx || doc).querySelector(sel); }
  function el(tag, cls, texto) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (texto !== undefined && texto !== null) e.textContent = String(texto);
    return e;
  }
  function mostrar(parte) {
    Array.prototype.forEach.call(doc.querySelectorAll('[data-parte]'), function (p) {
      p.hidden = p.getAttribute('data-parte') !== parte;
    });
    var h1 = $('[data-parte="' + parte + '"] h1');
    if (h1) h1.focus();
  }

  function post(url, corpo) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      body: JSON.stringify(corpo),
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error'
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (dados) { return { status: res.status, dados: dados || {} }; });
    });
  }

  /* --------------------------------------------------------- formulário */

  var form = $('[data-titular-form]');
  var erros = $('[data-erros]');
  var cpf = doc.getElementById('t-cpf');
  var email = doc.getElementById('t-email');
  var detalhe = doc.getElementById('t-detalhe');
  var blocoDetalhe = $('[data-detalhe]');

  cpf.addEventListener('input', function () {
    var d = cpf.value.replace(/\D+/g, '').slice(0, 11);
    var f = d;
    if (d.length > 9) f = d.slice(0, 3) + '.' + d.slice(3, 6) + '.' + d.slice(6, 9) + '-' + d.slice(9);
    else if (d.length > 6) f = d.slice(0, 3) + '.' + d.slice(3, 6) + '.' + d.slice(6);
    else if (d.length > 3) f = d.slice(0, 3) + '.' + d.slice(3);
    cpf.value = f;
  });

  Array.prototype.forEach.call(form.elements.tipo, function (r) {
    r.addEventListener('change', function () { blocoDetalhe.hidden = form.elements.tipo.value !== 'outro'; });
  });

  function cpfValido(c) {
    if (!/^\d{11}$/.test(c) || /^(\d)\1{10}$/.test(c)) return false;
    for (var t = 9; t < 11; t++) {
      var soma = 0;
      for (var i = 0; i < t; i++) soma += Number(c[i]) * (t + 1 - i);
      if (((soma * 10) % 11) % 10 !== Number(c[t])) return false;
    }
    return true;
  }

  function mostrarErros(lista) {
    erros.textContent = '';
    erros.appendChild(el('p', null, 'Confira antes de enviar:'));
    var ul = el('ul');
    lista.forEach(function (item) {
      var li = el('li');
      var a = el('a', null, item[1]);
      a.href = '#' + item[0];
      a.addEventListener('click', function (e) { e.preventDefault(); doc.getElementById(item[0]).focus(); });
      li.appendChild(a);
      ul.appendChild(li);
    });
    erros.appendChild(ul);
    erros.hidden = false;
    erros.focus();
  }

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var numero = cpf.value.replace(/\D+/g, '');
    var endereco = email.value.trim().toLowerCase();
    var tipo = form.elements.tipo.value;
    var problemas = [];
    [cpf, email, detalhe].forEach(function (c) { c.removeAttribute('aria-invalid'); });
    if (!cpfValido(numero)) { problemas.push(['t-cpf', 'O CPF não é válido.']); cpf.setAttribute('aria-invalid', 'true'); }
    if (!/^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,24}$/.test(endereco)) {
      problemas.push(['t-email', 'Digite um e-mail válido.']);
      email.setAttribute('aria-invalid', 'true');
    }
    if (tipo === 'outro' && !detalhe.value.trim()) {
      problemas.push(['t-detalhe', 'Conte o que você precisa.']);
      detalhe.setAttribute('aria-invalid', 'true');
    }
    if (problemas.length) { mostrarErros(problemas); return; }
    erros.hidden = true;
    var botao = $('[data-enviar]');
    botao.disabled = true;
    botao.textContent = 'Enviando…';
    var corpo = { cpf: numero, email: endereco, tipo: tipo };
    if (tipo === 'outro') corpo.detalhe = detalhe.value.trim();
    post('/api/meus-dados', corpo).then(function (r) {
      if (r.status === 202) { form.reset(); blocoDetalhe.hidden = true; mostrar('recebido'); return; }
      if (r.status === 429) { mostrarErros([['t-cpf', r.dados.erro || 'Muitos pedidos em pouco tempo. Tente mais tarde.']]); return; }
      mostrarErros([['t-cpf', 'Não foi possível enviar. Confira os dados e tente de novo.']]);
    }).catch(function () {
      mostrarErros([['t-cpf', 'Sem conexão. Verifique a internet e tente de novo.']]);
    }).then(function () {
      botao.disabled = false;
      botao.textContent = 'Enviar pedido';
    });
  });

  /* ------------------------------------------------------- link aberto */

  var ROTULOS = {
    protocolo: 'Protocolo', recebido_em: 'Recebido em', nome: 'Nome', cpf: 'CPF', data_nascimento: 'Nascimento',
    celular: 'Celular', email: 'E-mail', valor_pedido: 'Valor pedido', parcelas: 'Parcelas',
    renda_mensal: 'Renda mensal informada', ocupacao: 'Ocupação', etapa_atual: 'Etapa atual', motivo: 'Motivo',
    autorizou_consulta_scr_em: 'Autorizou a consulta ao SCR em', scr_consultado_em: 'SCR consultado em',
    declaracao_titular_em: 'Declarou ser o titular em', aceita_ofertas: 'Aceita receber ofertas',
    versao_dos_textos_aceitos: 'Versão dos textos aceitos', dados_guardados_ate: 'Dados guardados até',
    indicado_por: 'Chegou pelo link do parceiro'
  };
  var ROTULOS_CONTATO = {
    cadastrado_em: 'Cadastrado em', nome: 'Nome', cpf: 'CPF', celular: 'Celular', email: 'E-mail',
    como_chegou: 'Como você falou com a GiroCred', primeiro_contato_em: 'Primeiro retorno da equipe em',
    dados_guardados_ate: 'Dados guardados até'
  };
  var moeda = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL', maximumFractionDigits: 0 });
  var copia = null;

  function valorLegivel(chave, v) {
    if (v === null || v === undefined || v === '') return '—';
    if (typeof v === 'boolean') return v ? 'Sim' : 'Não';
    if (chave === 'valor_pedido') return moeda.format(v);
    return String(v);
  }

  function renderizarCopia(d) {
    copia = d;
    $('[data-copia-meta]').textContent = 'Cópia gerada em ' + d.gerado_em + ' (solicitação ' + d.protocolo_solicitacao + ').';
    $('[data-copia-origem]').textContent = d.origem_dos_dados;
    $('[data-copia-finalidade]').textContent = d.finalidade;
    var alvo = $('[data-copia-conteudo]');
    alvo.textContent = '';
    var manuais = d.contatos_cadastrados_pela_equipe || [];
    if (!d.pedidos.length && !manuais.length) alvo.appendChild(el('p', null, 'Não encontramos pedidos ativos com este CPF e este e-mail.'));
    d.pedidos.forEach(function (p) {
      var secao = el('section', 'copia-pedido');
      secao.appendChild(el('h2', null, 'Pedido ' + p.protocolo));
      var dl = el('dl', 'copia-dados');
      Object.keys(ROTULOS).forEach(function (k) {
        if (!(k in p) || k === 'protocolo') return;
        var div = el('div');
        div.appendChild(el('dt', null, ROTULOS[k]));
        div.appendChild(el('dd', null, valorLegivel(k, p[k])));
        dl.appendChild(div);
      });
      secao.appendChild(dl);
      if (p.historico && p.historico.length) {
        secao.appendChild(el('h3', null, 'Histórico do pedido'));
        var ol = el('ol', 'copia-historico');
        p.historico.forEach(function (h) { ol.appendChild(el('li', null, h.em + ': ' + h.etapa)); });
        secao.appendChild(ol);
      }
      alvo.appendChild(secao);
    });
    manuais.forEach(function (c) {
      var secao = el('section', 'copia-pedido');
      secao.appendChild(el('h2', null, 'Contato cadastrado pela equipe'));
      secao.appendChild(el('p', null, 'Quando você falou com a GiroCred e pediu ou aceitou um retorno, a equipe anotou estes dados para responder e mandar o link do formulário. Não é pedido de crédito: sem o formulário não há análise nem consulta ao SCR.'));
      var dl = el('dl', 'copia-dados');
      Object.keys(ROTULOS_CONTATO).forEach(function (k) {
        if (!(k in c)) return;
        var div = el('div');
        div.appendChild(el('dt', null, ROTULOS_CONTATO[k]));
        div.appendChild(el('dd', null, valorLegivel(k, c[k])));
        dl.appendChild(div);
      });
      secao.appendChild(dl);
      alvo.appendChild(secao);
    });
    alvo.appendChild(el('p', 'titular-rodape', d.observacao));
    mostrar('copia');
  }

  $('[data-baixar]').addEventListener('click', function () {
    if (!copia) return;
    var blob = new Blob([JSON.stringify(copia, null, 2)], { type: 'application/json' });
    var url = URL.createObjectURL(blob);
    var a = el('a');
    a.href = url;
    a.download = 'meus-dados-girocred-' + copia.protocolo_solicitacao + '.json';
    doc.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  });
  $('[data-imprimir]').addEventListener('click', function () { window.print(); });

  $('[data-confirmar]').addEventListener('click', function () {
    var botao = this;
    botao.disabled = true;
    post('/api/meus-dados/confirmar', { token: segredo }).then(function (r) {
      if (r.status !== 200) { mostrar('invalido'); return; }
      segredo = '';
      var feito = 'Você não vai mais receber ofertas da GiroCred. Se fizer um novo pedido de cotação, pode escolher de novo.';
      if (r.dados.contatos) feito += ' O cadastro que a equipe tinha feito com os seus dados foi apagado.';
      $('[data-feito-texto]').textContent = feito;
      mostrar('feito');
    }).catch(function () { botao.disabled = false; });
  });

  if (segredo) {
    $('[data-parte="pedido"]').hidden = true;
    post('/api/meus-dados/abrir', { token: segredo }).then(function (r) {
      if (r.status !== 200) { mostrar('invalido'); return; }
      if (r.dados.tipo === 'copia') { renderizarCopia(r.dados.dados); return; }
      if (r.dados.ja_feito) {
        $('[data-feito-texto]').textContent = 'Este pedido já foi atendido: você não recebe mais ofertas da GiroCred.';
        mostrar('feito');
        return;
      }
      var texto;
      if (r.dados.pedidos) {
        texto = 'Encontramos ' + r.dados.pedidos + (r.dados.pedidos === 1 ? ' pedido' : ' pedidos') + ' com o seu CPF e este e-mail. Confirme abaixo e deixamos de enviar ofertas. Contatos sobre um pedido em andamento continuam.';
        if (r.dados.contatos) texto += ' A equipe também tem um cadastro seu, feito quando você falou com a GiroCred: ao confirmar, esse cadastro é apagado.';
      } else if (r.dados.contatos) {
        texto = 'A equipe da GiroCred tem um cadastro seu, feito quando você falou com a gente, mas você ainda não fez um pedido pelo site. Se confirmar, esse cadastro é apagado e ninguém liga mais por causa dele.';
      } else {
        texto = 'Não há pedidos ativos com o seu CPF e este e-mail. Se confirmar, registramos sua escolha.';
      }
      $('[data-ofertas-texto]').textContent = texto;
      mostrar('ofertas');
    }).catch(function () { mostrar('invalido'); });
  }
})();
