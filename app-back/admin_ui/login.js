/* GiroCred CRM — login. Envia JSON para ./entrar e recarrega a página se der certo. */
(function () {
  'use strict';
  var form = document.querySelector('[data-login]');
  if (!form) return;
  var erro = form.querySelector('[data-login-erro]');
  var botao = form.querySelector('[data-login-btn]');
  var codigo = form.elements.codigo;

  codigo.addEventListener('input', function () {
    codigo.value = codigo.value.replace(/\D+/g, '').slice(0, 6);
  });

  function mostrarErro(msg) {
    erro.textContent = msg;
    erro.hidden = false;
    erro.focus();
  }

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var usuario = form.elements.usuario.value.trim().toLowerCase();
    var senha = form.elements.senha.value;
    var cod = codigo.value.trim();
    if (!usuario || !senha || !/^\d{6}$/.test(cod)) {
      mostrarErro('Preencha usuário, senha e o código de 6 dígitos.');
      return;
    }
    botao.disabled = true;
    botao.textContent = 'Entrando…';
    fetch('entrar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      body: JSON.stringify({ usuario: usuario, senha: senha, codigo: cod }),
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error'
    }).then(function (res) {
      if (res.status === 204) { window.location.reload(); return; }
      form.elements.senha.value = '';
      codigo.value = '';
      if (res.status === 429) mostrarErro('Muitas tentativas. Aguarde 15 minutos e tente de novo.');
      else mostrarErro('Usuário, senha ou código inválidos.');
    }).catch(function () {
      mostrarErro('Não foi possível conectar. Verifique a rede e tente de novo.');
    }).then(function () {
      botao.disabled = false;
      botao.textContent = 'Entrar';
    });
  });
})();
