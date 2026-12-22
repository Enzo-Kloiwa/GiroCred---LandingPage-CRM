/* GiroCred CRM — aceite de convite.
 *
 * O segredo do convite vem depois do "#" no link: o navegador não o manda ao servidor ao abrir a
 * página, então ele não aparece em nenhum registro de acesso. Este script lê o segredo, tira-o da
 * barra de endereço (para não ficar visível em tela compartilhada) e o envia só no corpo do POST.
 * Nada é guardado no navegador.
 */
(function () {
  'use strict';

  var doc = document;
  var segredo = (window.location.hash || '').replace(/^#/, '');
  if (segredo && window.history && window.history.replaceState) {
    window.history.replaceState(null, '', window.location.pathname);
  }

  // Outro link de convite aberto nesta mesma aba: recarrega para ler o segredo novo.
  window.addEventListener('hashchange', function () { window.location.reload(); });

  function $(sel) { return doc.querySelector(sel); }
  function mostrar(tela) {
    Array.prototype.forEach.call(doc.querySelectorAll('[data-tela]'), function (t) {
      t.hidden = t.getAttribute('data-tela') !== tela;
    });
    var titulo = $('[data-tela="' + tela + '"] h1');
    if (titulo) { titulo.setAttribute('tabindex', '-1'); titulo.focus(); }
  }
  function invalido(titulo, texto) {
    if (titulo) $('[data-invalido-titulo]').textContent = titulo;
    if (texto) $('[data-invalido-texto]').textContent = texto;
    mostrar('invalido');
  }

  function post(acao, corpo) {
    return fetch('convite/' + acao, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      body: JSON.stringify(corpo),
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error'
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (dados) {
        return { status: res.status, dados: dados || {} };
      });
    });
  }

  var dataHora = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short' });

  if (!/^[A-Za-z0-9_-]{20,100}$/.test(segredo)) {
    invalido('Abra o link completo do convite',
      'Use o link exatamente como ele chegou para você (por e-mail ou mensagem). Se você recarregou esta página, abra o link de novo.');
    return;
  }

  post('abrir', { token: segredo }).then(function (r) {
    if (r.status === 429) { invalido('Muitas tentativas', 'Aguarde 15 minutos e abra o link de novo.'); return; }
    if (r.status !== 200) { invalido(); return; }
    var c = r.dados;
    if (c.tipo === 'redefinir') {
      $('[data-form-titulo]').textContent = 'Refaça sua senha e o código';
      $('[data-enviar]').textContent = 'Salvar meu novo acesso';
      $('[data-pronto-titulo]').textContent = 'Pronto, seu acesso foi refeito';
    }
    $('[data-c="usuario"]').textContent = c.usuario;
    $('[data-c="usuario-final"]').textContent = c.usuario;
    $('[data-c="papel"]').textContent = c.papel;
    if (c.convidado_por) $('[data-c="convidado_por"]').textContent = c.convidado_por;
    else $('[data-c-linha="convidado_por"]').hidden = true;
    $('[data-c="expira_em"]').textContent = dataHora.format(new Date(c.expira_em));
    $('[data-c="chave"]').textContent = c.chave;
    if (c.qr) { var img = $('[data-qr]'); img.src = c.qr; img.hidden = false; }
    mostrar('formulario');
  }).catch(function () {
    invalido('Não foi possível abrir o convite', 'Verifique a internet e abra o link de novo.');
  });

  var form = $('[data-convite-form]');
  var erro = $('[data-erro]');
  var botao = $('[data-enviar]');
  var codigo = doc.getElementById('codigo');
  codigo.addEventListener('input', function () { codigo.value = codigo.value.replace(/\D+/g, '').slice(0, 6); });

  function mostrarErro(msg, campo) {
    erro.textContent = msg;
    erro.hidden = false;
    (campo || erro).focus();
  }

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var senha = doc.getElementById('senha').value;
    var senha2 = doc.getElementById('senha2').value;
    if (senha.length < 12) { mostrarErro('A senha precisa ter pelo menos 12 caracteres.', doc.getElementById('senha')); return; }
    if (senha !== senha2) { mostrarErro('As duas senhas não são iguais.', doc.getElementById('senha2')); return; }
    if (!/^\d{6}$/.test(codigo.value)) { mostrarErro('Digite o código de 6 números que aparece no app.', codigo); return; }
    erro.hidden = true;
    botao.disabled = true;
    var texto = botao.textContent;
    botao.textContent = 'Conferindo…';
    post('aceitar', { token: segredo, senha: senha, codigo: codigo.value }).then(function (r) {
      if (r.status === 200) {
        doc.getElementById('senha').value = doc.getElementById('senha2').value = codigo.value = '';
        segredo = '';
        mostrar('pronto');
        return;
      }
      codigo.value = '';
      if (r.status === 410) { invalido(null, r.dados.erro); return; }
      mostrarErro(r.dados.erro || 'Não foi possível concluir. Tente de novo.');
    }).catch(function () {
      mostrarErro('Não foi possível conectar. Verifique a internet e tente de novo.');
    }).then(function () {
      botao.disabled = false;
      botao.textContent = texto;
    });
  });
})();
