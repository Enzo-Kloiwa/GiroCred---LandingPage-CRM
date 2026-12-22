/*!
 * GiroCred — comportamento da landing page (sem dependências).
 *
 * Privacidade por padrão:
 * - Nenhum dado do formulário vai para localStorage, sessionStorage, cookies ou console.
 * - O envio é POST com JSON no corpo (nunca na URL) para o endereço do atributo action do formulário.
 * - Com data-demo="true" no <form>, nada é enviado: serve só para testar a interface.
 * - O formulário é limpo ao sair da página (computadores compartilhados).
 */
(function () {
  'use strict';

  var doc = document;
  var root = doc.documentElement;
  var reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  var finePointer = window.matchMedia('(pointer: fine)');

  function $(sel, ctx) { return (ctx || doc).querySelector(sel); }
  function $$(sel, ctx) { return Array.prototype.slice.call((ctx || doc).querySelectorAll(sel)); }

  /* ---------------------------------------------------------------------
     Cabeçalho e menu
     --------------------------------------------------------------------- */
  var header = $('[data-header]');
  if (header) {
    var onScroll = function () { header.classList.toggle('is-scrolled', window.scrollY > 8); };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();

    var toggle = $('[data-nav-toggle]', header);
    var list = $('[data-nav-list]', header);
    if (toggle && list) {
      var label = $('.visually-hidden', toggle);
      var setMenu = function (open) {
        toggle.setAttribute('aria-expanded', String(open));
        header.classList.toggle('menu-open', open);
        if (label) label.textContent = open ? 'Fechar menu' : 'Abrir menu';
      };
      toggle.addEventListener('click', function () {
        setMenu(toggle.getAttribute('aria-expanded') !== 'true');
      });
      list.addEventListener('click', function (e) {
        if (e.target.closest('a')) setMenu(false);
      });
      doc.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && header.classList.contains('menu-open')) {
          setMenu(false);
          toggle.focus();
        }
      });
      var wide = window.matchMedia('(min-width: 960px)');
      var onWide = function (e) { if (e.matches) setMenu(false); };
      if (wide.addEventListener) wide.addEventListener('change', onWide);
      else if (wide.addListener) wide.addListener(onWide);
    }
  }

  /* ---------------------------------------------------------------------
     Título do hero: palavras entram com desfoque (inspirado no BlurText).
     Leitores de tela recebem o texto inteiro, sem os pedaços.
     --------------------------------------------------------------------- */
  var title = $('[data-split]');
  if (title && !reduceMotion.matches) {
    var text = title.textContent.replace(/\s+/g, ' ').trim();
    var words = text.split(' ');
    var temPonto = !!title.querySelector('.ponto');
    title.textContent = '';
    var sr = doc.createElement('span');
    sr.className = 'visually-hidden';
    sr.textContent = text;
    var vis = doc.createElement('span');
    vis.setAttribute('aria-hidden', 'true');
    words.forEach(function (w, i) {
      var s = doc.createElement('span');
      s.className = 'w';
      var ultima = i === words.length - 1;
      if (ultima && temPonto && w.slice(-1) === '.') {
        // o ponto final continua sendo o pingo da marca
        s.textContent = w.slice(0, -1);
        var ponto = doc.createElement('span');
        ponto.className = 'ponto';
        ponto.textContent = '.';
        s.appendChild(ponto);
      } else {
        s.textContent = w;
      }
      s.style.setProperty('--i', i);
      vis.appendChild(s);
      if (!ultima) vis.appendChild(doc.createTextNode(' '));
    });
    title.appendChild(sr);
    title.appendChild(vis);
  }

  /* ---------------------------------------------------------------------
     O giro do topo: para de girar quando sai da tela (economiza bateria).
     --------------------------------------------------------------------- */
  var hero = $('.hero');
  if (hero && $('.giro', hero) && 'IntersectionObserver' in window) {
    new IntersectionObserver(function (entries) {
      hero.classList.toggle('is-parado', !entries[0].isIntersecting);
    }).observe(hero);
  }

  /* ---------------------------------------------------------------------
     Botão com efeito ímã (inspirado no Magnet) e destaque que segue o cursor
     (inspirado no SpotlightCard). Só com mouse e sem preferência por menos movimento.
     --------------------------------------------------------------------- */
  if (finePointer.matches && !reduceMotion.matches) {
    $$('[data-magnet]').forEach(function (el) {
      el.addEventListener('pointermove', function (e) {
        var r = el.getBoundingClientRect();
        el.style.setProperty('--tx', ((e.clientX - (r.left + r.width / 2)) * 0.22).toFixed(1) + 'px');
        el.style.setProperty('--ty', ((e.clientY - (r.top + r.height / 2)) * 0.3).toFixed(1) + 'px');
      });
      el.addEventListener('pointerleave', function () {
        el.style.setProperty('--tx', '0px');
        el.style.setProperty('--ty', '0px');
      });
    });

    $$('[data-spotlight]').forEach(function (el) {
      el.addEventListener('pointermove', function (e) {
        var r = el.getBoundingClientRect();
        el.style.setProperty('--mx', (e.clientX - r.left).toFixed(0) + 'px');
        el.style.setProperty('--my', (e.clientY - r.top).toFixed(0) + 'px');
      });
    });
  }

  /* ---------------------------------------------------------------------
     "Como funciona": as etapas aparecem em sequência e a linha se desenha.
     --------------------------------------------------------------------- */
  var steps = $$('[data-steps] > li');
  if (steps.length && 'IntersectionObserver' in window && !reduceMotion.matches) {
    root.classList.add('reveal-on');
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (en.isIntersecting) {
          en.target.classList.add('is-visible');
          io.unobserve(en.target);
        }
      });
    }, { threshold: 0.3, rootMargin: '0px 0px -8% 0px' });
    steps.forEach(function (s, i) {
      s.style.setProperty('--d', (i * 180) + 'ms');
      io.observe(s);
    });
    // Garantia: na impressão, tudo aparece.
    window.addEventListener('beforeprint', function () {
      steps.forEach(function (s) { s.classList.add('is-visible'); });
    });
  } else {
    steps.forEach(function (s) { s.classList.add('is-visible'); });
  }

  /* ---------------------------------------------------------------------
     Faixa de compromissos em rolagem contínua (inspirada no LogoLoop).
     --------------------------------------------------------------------- */
  var trust = $('[data-marquee]');
  if (trust && !reduceMotion.matches) {
    var rail = trust.querySelector('.trust-rail');
    var track = rail && rail.querySelector('.trust-track');
    if (track) {
      var clone = track.cloneNode(true);
      clone.setAttribute('aria-hidden', 'true');
      clone.classList.add('is-clone');
      rail.appendChild(clone);
      trust.classList.add('is-animated');
    }
  }

  /* ---------------------------------------------------------------------
     Perguntas frequentes: <details> nativo, com abertura suave.
     --------------------------------------------------------------------- */
  $$('[data-accordion]').forEach(function (item) {
    var summary = $('summary', item);
    var body = $('.faq-body', item);
    if (!summary || !body) return;
    var busy = false;
    var done = function (fn) {
      var finished = false;
      var finish = function () { if (finished) return; finished = true; fn(); busy = false; };
      body.addEventListener('transitionend', finish, { once: true });
      setTimeout(finish, 450);
    };
    summary.addEventListener('click', function (e) {
      if (reduceMotion.matches) return;
      e.preventDefault();
      if (busy) return;
      busy = true;
      if (item.open) {
        body.style.height = body.offsetHeight + 'px';
        void body.offsetHeight;
        item.classList.add('is-closing');
        body.style.height = '0px';
        done(function () { item.open = false; item.classList.remove('is-closing'); body.style.height = ''; });
      } else {
        item.open = true;
        var h = body.scrollHeight;
        body.style.height = '0px';
        void body.offsetHeight;
        body.style.height = h + 'px';
        done(function () { body.style.height = ''; });
      }
    });
  });

  /* ---------------------------------------------------------------------
     Formulário de cotação em 3 etapas
     --------------------------------------------------------------------- */
  var form = $('[data-quote-form]');
  if (form) initQuoteForm(form);

  function initQuoteForm(form) {
    var stepEls = $$('[data-step]', form);
    var stepperItems = $$('[data-stepper-item]', form);
    var errorBox = $('[data-error-summary]', form);
    var success = $('[data-success]', form.parentNode);
    var submitBtn = $('[data-submit]', form);
    var summaryBox = $('[data-summary]', form);
    var current = 0;
    var touched = {};
    var DEMO = form.getAttribute('data-demo') === 'true';

    // Aberto direto do disco (duplo clique no index.html), o formulário não tem servidor
    // para receber o pedido. Em produção isso nunca acontece; o aviso existe para os testes.
    var SEM_SERVIDOR = window.location.protocol === 'file:';
    var MSG_SEM_SERVIDOR = 'Este arquivo foi aberto direto do computador, e assim o pedido não chega ao CRM. ' +
      'Ligue o servidor (py -m app) e abra o site em http://127.0.0.1:8000.';
    if (SEM_SERVIDOR && !DEMO) {
      var avisoLocal = doc.createElement('p');
      avisoLocal.className = 'aviso-local';
      avisoLocal.setAttribute('role', 'note');
      avisoLocal.textContent = MSG_SEM_SERVIDOR;
      form.parentNode.insertBefore(avisoLocal, form);
    }
    var VERSAO_TEXTOS = form.getAttribute('data-versao-textos') || '';
    // Indicação de parceiro: o link /p/<código> traz o visitante com ?parceiro=<código> no endereço.
    // O código só diz quem indicou (não é dado pessoal) e não é guardado no navegador.
    var PARCEIRO = (function () {
      try {
        var c = new URLSearchParams(window.location.search).get('parceiro');
        return c && /^[a-hjkmnp-z2-9]{8}$/.test(c) ? c : null;
      } catch (e) { return null; }
    })();

    /* ----- máscaras ----- */
    var onlyDigits = function (v) { return String(v || '').replace(/\D+/g, ''); };
    var masks = {
      currency: function (v) {
        var d = onlyDigits(v).replace(/^0+/, '').slice(0, 9);
        return d ? Number(d).toLocaleString('pt-BR') : '';
      },
      int: function (v) { return onlyDigits(v).replace(/^0+/, '').slice(0, 3); },
      cpf: function (v) {
        var d = onlyDigits(v).slice(0, 11);
        if (d.length > 9) return d.replace(/^(\d{3})(\d{3})(\d{3})(\d{1,2})$/, '$1.$2.$3-$4');
        if (d.length > 6) return d.replace(/^(\d{3})(\d{3})(\d{1,3})$/, '$1.$2.$3');
        if (d.length > 3) return d.replace(/^(\d{3})(\d{1,3})$/, '$1.$2');
        return d;
      },
      phone: function (v) {
        var d = onlyDigits(v).slice(0, 11);
        if (d.length > 10) return d.replace(/^(\d{2})(\d{5})(\d{4})$/, '($1) $2-$3');
        if (d.length > 6) return d.replace(/^(\d{2})(\d{4})(\d{0,4})$/, '($1) $2-$3');
        if (d.length > 2) return d.replace(/^(\d{2})(\d{0,5})$/, '($1) $2');
        return d.length ? '(' + d : '';
      },
      date: function (v) {
        var d = onlyDigits(v).slice(0, 8);
        if (d.length > 4) return d.replace(/^(\d{2})(\d{2})(\d{1,4})$/, '$1/$2/$3');
        if (d.length > 2) return d.replace(/^(\d{2})(\d{1,2})$/, '$1/$2');
        return d;
      }
    };
    $$('[data-mask]', form).forEach(function (input) {
      var type = input.getAttribute('data-mask');
      input.addEventListener('input', function () {
        var before = input.value;
        var after = masks[type](before);
        if (after !== before) input.value = after;
      });
    });

    /* ----- validação ----- */
    function cpfValido(cpf) {
      var d = onlyDigits(cpf);
      if (d.length !== 11 || /^(\d)\1{10}$/.test(d)) return false;
      for (var t = 9; t < 11; t++) {
        var soma = 0;
        for (var i = 0; i < t; i++) soma += Number(d[i]) * (t + 1 - i);
        var dv = ((soma * 10) % 11) % 10;
        if (dv !== Number(d[t])) return false;
      }
      return true;
    }

    function parseData(v) {
      var m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(v || '');
      if (!m) return null;
      var dia = Number(m[1]), mes = Number(m[2]), ano = Number(m[3]);
      var dt = new Date(ano, mes - 1, dia);
      if (dt.getFullYear() !== ano || dt.getMonth() !== mes - 1 || dt.getDate() !== dia) return null;
      return dt;
    }

    function idade(dt) {
      var hoje = new Date();
      var anos = hoje.getFullYear() - dt.getFullYear();
      var m = hoje.getMonth() - dt.getMonth();
      if (m < 0 || (m === 0 && hoje.getDate() < dt.getDate())) anos--;
      return anos;
    }

    function limite(input, nome) {
      var v = input.getAttribute(nome);
      return v === null || v === '' ? null : Number(v);
    }

    var rules = {
      valor: function (el) {
        var n = Number(onlyDigits(el.value));
        if (!n) return 'Informe o valor que você precisa. Ex.: 2.500';
        var min = limite(el, 'data-min'), max = limite(el, 'data-max');
        if (min !== null && n < min) return 'O valor mínimo é R$ ' + min.toLocaleString('pt-BR') + '.';
        if (max !== null && n > max) return 'O valor máximo é R$ ' + max.toLocaleString('pt-BR') + '.';
        return '';
      },
      parcelas: function (el) {
        var n = Number(onlyDigits(el.value));
        if (!n) return 'Informe em quantas parcelas quer pagar. Ex.: 12';
        var max = limite(el, 'data-max');
        if (max !== null && n > max) return 'O número máximo de parcelas é ' + max + '.';
        return '';
      },
      nome: function (el) {
        var v = el.value.replace(/\s+/g, ' ').trim();
        if (v.split(' ').length < 2 || v.length < 5) return 'Informe seu nome completo, como no documento.';
        if (/[0-9@#$%&*_=+<>{}\[\]]/.test(v)) return 'Use só letras no nome.';
        return '';
      },
      cpf: function (el) { return cpfValido(el.value) ? '' : 'CPF inválido. Confira os 11 números.'; },
      nascimento: function (el) {
        var dt = parseData(el.value);
        if (!dt) return 'Data inválida. Use o formato DD/MM/AAAA.';
        var anos = idade(dt);
        if (anos < 18) return 'É preciso ter 18 anos ou mais para pedir crédito.';
        if (anos > 110) return 'Confira o ano de nascimento.';
        return '';
      },
      celular: function (el) {
        var d = onlyDigits(el.value);
        if (d.length !== 11 || d[2] !== '9' || Number(d.slice(0, 2)) < 11) return 'Informe um celular com DDD. Ex.: (11) 91234-5678';
        return '';
      },
      email: function (el) {
        return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(el.value.trim()) ? '' : 'E-mail inválido. Ex.: nome@email.com';
      },
      faixa_renda: function (el) { return el.value ? '' : 'Escolha a faixa da sua renda mensal.'; },
      ocupacao: function (el) { return el.value ? '' : 'Escolha sua ocupação principal.'; },
      autorizacao_scr: function (el) { return el.checked ? '' : 'Para analisar o pedido, precisamos da sua autorização de consulta ao SCR.'; },
      declaracao_titular: function (el) { return el.checked ? '' : 'Confirme que os dados são seus e que você tem 18 anos ou mais.'; }
    };

    function errorEl(field) { return $('#' + field.id + '-erro', form); }

    function setError(field, msg) {
      var out = errorEl(field);
      var box = field.type === 'checkbox' ? field.closest('.check') : null;
      if (msg) {
        field.setAttribute('aria-invalid', 'true');
        if (out) { out.textContent = msg; out.hidden = false; }
        if (box) box.classList.add('is-invalid');
      } else {
        field.removeAttribute('aria-invalid');
        if (out) { out.textContent = ''; out.hidden = true; }
        if (box) box.classList.remove('is-invalid');
      }
    }

    function check(field) {
      var rule = rules[field.name];
      var msg = rule ? rule(field) : '';
      setError(field, msg);
      return msg;
    }

    function fieldsOf(stepEl) { return $$('input, select', stepEl).filter(function (f) { return rules[f.name]; }); }

    function validateStep(index) {
      var problems = [];
      fieldsOf(stepEls[index]).forEach(function (f) {
        touched[f.name] = true;
        var msg = check(f);
        if (msg) problems.push({ field: f, msg: msg });
      });
      showSummary(problems);
      return problems.length === 0;
    }

    function labelText(f) {
      if (f.getAttribute('data-error-label')) return f.getAttribute('data-error-label');
      var l = form.querySelector('label[for="' + f.id + '"]');
      var t = l ? l.textContent.replace(/\s+/g, ' ').trim() : f.name;
      return t.length > 60 ? t.slice(0, 57).trim() + '…' : t;
    }

    function showSummary(problems, message) {
      if (!errorBox) return;
      if (!problems.length && !message) { errorBox.hidden = true; errorBox.textContent = ''; return; }
      errorBox.textContent = '';
      var p = doc.createElement('p');
      p.textContent = message || (problems.length === 1 ? 'Corrija 1 campo para continuar:' : 'Corrija ' + problems.length + ' campos para continuar:');
      errorBox.appendChild(p);
      if (problems.length) {
        var ul = doc.createElement('ul');
        problems.forEach(function (pr) {
          var li = doc.createElement('li');
          var a = doc.createElement('a');
          a.href = '#' + pr.field.id;
          a.textContent = labelText(pr.field) + ': ' + pr.msg;
          a.addEventListener('click', function (e) { e.preventDefault(); pr.field.focus(); });
          li.appendChild(a);
          ul.appendChild(li);
        });
        errorBox.appendChild(ul);
      }
      errorBox.hidden = false;
      errorBox.focus();
    }

    // Revalida ao sair do campo depois da primeira tentativa (não interrompe quem ainda está digitando).
    $$('input, select', form).forEach(function (f) {
      if (!rules[f.name]) return;
      var ev = (f.type === 'checkbox' || f.tagName === 'SELECT') ? 'change' : 'blur';
      f.addEventListener(ev, function () { if (touched[f.name]) check(f); });
      f.addEventListener('input', function () { if (touched[f.name] && f.getAttribute('aria-invalid') === 'true') check(f); });
    });

    /* ----- navegação entre etapas ----- */
    function goTo(index, opts) {
      opts = opts || {};
      var back = index < current;
      stepEls.forEach(function (s, i) {
        s.classList.toggle('is-active', i === index);
        s.classList.toggle('is-back', i === index && back);
      });
      stepperItems.forEach(function (it, i) {
        it.classList.toggle('is-current', i === index);
        it.classList.toggle('is-done', i < index);
        if (i === index) it.setAttribute('aria-current', 'step'); else it.removeAttribute('aria-current');
      });
      current = index;
      if (index === stepEls.length - 1) renderSummary();
      showSummary([]);
      if (opts.initial) return;
      var focusTarget = opts.focus || $('.step-title', stepEls[index]);
      if (focusTarget) focusTarget.focus({ preventScroll: true });
      var top = form.getBoundingClientRect().top + window.scrollY - 100;
      if (window.scrollY > top) window.scrollTo({ top: top, behavior: reduceMotion.matches ? 'auto' : 'smooth' });
    }

    $$('[data-next]', form).forEach(function (btn) {
      btn.addEventListener('click', function () { if (validateStep(current)) goTo(current + 1); });
    });
    $$('[data-prev]', form).forEach(function (btn) {
      btn.addEventListener('click', function () { goTo(current - 1); });
    });

    /* ----- revisão (Decreto 7.962/2013, art. 4º, II: corrigir antes de enviar) ----- */
    function optionText(sel) {
      var o = sel.options[sel.selectedIndex];
      return o && o.value ? o.textContent : '';
    }
    function mascaraCpf(v) {
      var d = onlyDigits(v);
      return d.length === 11 ? d.slice(0, 3) + '.***.***-' + d.slice(9) : '';
    }

    function renderSummary() {
      if (!summaryBox) return;
      var f = form.elements;
      var grupos = [
        { step: 0, focus: 'valor', itens: [
          ['Valor desejado', f.valor.value ? 'R$ ' + f.valor.value : ''],
          ['Parcelas', f.parcelas.value ? f.parcelas.value + 'x' : '']
        ] },
        { step: 1, focus: 'nome', itens: [
          ['Nome', f.nome.value.trim()],
          ['CPF', mascaraCpf(f.cpf.value)],
          ['Nascimento', f.nascimento.value],
          ['Celular', f.celular.value],
          ['E-mail', f.email.value.trim()],
          ['Renda mensal', optionText(f.faixa_renda)],
          ['Ocupação', optionText(f.ocupacao)]
        ] }
      ];
      summaryBox.textContent = '';
      grupos.forEach(function (g) {
        var box = doc.createElement('div');
        box.className = 'resumo-grupo';
        var dl = doc.createElement('dl');
        g.itens.forEach(function (it) {
          var row = doc.createElement('div');
          var dt = doc.createElement('dt'); dt.textContent = it[0];
          var dd = doc.createElement('dd'); dd.textContent = it[1] || '—';
          row.appendChild(dt); row.appendChild(dd); dl.appendChild(row);
        });
        var edit = doc.createElement('button');
        edit.type = 'button';
        edit.className = 'btn-link';
        edit.textContent = g.step === 0 ? 'Editar simulação' : 'Editar dados';
        edit.addEventListener('click', function () { goTo(g.step, { focus: form.elements[g.focus] }); });
        box.appendChild(dl);
        box.appendChild(edit);
        summaryBox.appendChild(box);
      });
    }

    /* ----- envio ----- */
    function payload() {
      var f = form.elements;
      var dt = parseData(f.nascimento.value);
      var pad = function (n) { return (n < 10 ? '0' : '') + n; };
      return {
        valor: Number(onlyDigits(f.valor.value)),
        parcelas: Number(onlyDigits(f.parcelas.value)),
        nome: f.nome.value.replace(/\s+/g, ' ').trim(),
        cpf: onlyDigits(f.cpf.value),
        data_nascimento: dt ? dt.getFullYear() + '-' + pad(dt.getMonth() + 1) + '-' + pad(dt.getDate()) : '',
        celular: onlyDigits(f.celular.value),
        email: f.email.value.trim().toLowerCase(),
        faixa_renda: f.faixa_renda.value,
        ocupacao: f.ocupacao.value,
        autorizacao_scr: f.autorizacao_scr.checked,
        declaracao_titular: f.declaracao_titular.checked,
        marketing_optin: f.marketing_optin.checked,
        versao_textos: VERSAO_TEXTOS,
        parceiro: PARCEIRO
      };
    }

    function showSuccess(info) {
      form.reset();
      form.hidden = true;
      if (!success) return;
      var proto = $('[data-protocolo]', success);
      if (proto) {
        if (info && info.protocolo) {
          proto.textContent = 'Número do pedido: ' + String(info.protocolo).slice(0, 40);
          proto.hidden = false;
        } else {
          proto.hidden = true;
        }
      }
      var demo = $('[data-demo-aviso]', success);
      if (demo) demo.hidden = !(info && info.demo);
      success.hidden = false;
      success.focus();
    }

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      for (var i = 0; i < stepEls.length; i++) {
        if (!validateStep(i)) { if (i !== current) goTo(i); validateStep(i); return; }
      }

      // Robôs costumam preencher o campo escondido: fingimos sucesso e não enviamos nada.
      var hp = form.elements.website;
      if (hp && hp.value) { showSuccess({}); return; }

      if (DEMO) { showSuccess({ demo: true }); return; }
      if (SEM_SERVIDOR) { showSummary([], MSG_SEM_SERVIDOR); return; }

      var original = submitBtn.textContent;
      submitBtn.disabled = true;
      submitBtn.textContent = 'Enviando…';
      form.setAttribute('aria-busy', 'true');

      var controller = 'AbortController' in window ? new AbortController() : null;
      var timer = controller ? setTimeout(function () { controller.abort(); }, 20000) : null;

      fetch(form.action, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(payload()),
        credentials: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
        referrerPolicy: 'strict-origin-when-cross-origin',
        signal: controller ? controller.signal : undefined
      }).then(function (res) {
        if (!res.ok) { var err = new Error('http'); err.status = res.status; throw err; }
        return res.json().catch(function () { return {}; });
      }).then(function (data) {
        showSuccess({ protocolo: data && data.protocolo });
      }).catch(function (err) {
        var msg = 'Não foi possível enviar agora. Verifique sua conexão e tente de novo.';
        if (err && err.status === 429) msg = 'Muitas tentativas em pouco tempo. Aguarde alguns minutos e tente de novo.';
        else if (err && (err.status === 400 || err.status === 422)) msg = 'Alguns dados não foram aceitos. Revise as informações e tente de novo.';
        else if (err && (err.status === 404 || err.status === 405) && /^(localhost|127\.0\.0\.1|\[::1\])$/.test(window.location.hostname)) {
          // Página servida por outro programa (ex.: Live Server do VS Code), que não recebe pedidos.
          msg = 'Este endereço não recebe pedidos. Abra o site pelo servidor da GiroCred (py -m app), em http://127.0.0.1:8000.';
        }
        showSummary([], msg);
      }).then(function () {
        if (timer) clearTimeout(timer);
        submitBtn.disabled = false;
        submitBtn.textContent = original;
        form.removeAttribute('aria-busy');
      });
    });

    // Não deixa dados pessoais na página ao sair (cache de voltar/avançar, computador compartilhado).
    window.addEventListener('pagehide', function () { form.reset(); });

    goTo(0, { initial: true });
  }
})();
