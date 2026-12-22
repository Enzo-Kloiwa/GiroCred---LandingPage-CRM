/*!
 * GiroCred CRM — gráficos em SVG desenhados aqui mesmo (nenhuma biblioteca de fora).
 *
 * Cada função recebe um elemento "área" e uma configuração, e devolve um objeto com
 * desenhar(largura). O desenho é refeito quando a área muda de largura (ResizeObserver)
 * e, antes de imprimir, na largura do papel. Todo texto entra por textContent.
 *
 * Interação (igual em todos): passar o mouse mostra a dica; com o teclado, Tab chega
 * ao gráfico e as setas percorrem os pontos (Home/End vão às pontas, Esc esconde).
 */
(function () {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';
  var doc = document;

  /* ------------------------------------------------------------ utilidades */

  function svg(tag, attrs) {
    var e = doc.createElementNS(NS, tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (attrs[k] !== null && attrs[k] !== undefined) e.setAttribute(k, attrs[k]);
    });
    return e;
  }
  function el(tag, cls, texto) {
    var e = doc.createElement(tag);
    if (cls) e.className = cls;
    if (texto !== undefined && texto !== null) e.textContent = String(texto);
    return e;
  }
  function limpar(no) { while (no.firstChild) no.removeChild(no.firstChild); return no; }
  function txt(conteudo, attrs) {
    var t = svg('text', attrs);
    t.textContent = conteudo;
    return t;
  }
  function r1(n) { return Math.round(n * 10) / 10; }

  // Texto dentro de uma cor: branco ou quase preto, o que tiver mais contraste (WCAG).
  function luminancia(hex) {
    var h = hex.replace('#', '');
    var c = [0, 2, 4].map(function (i) {
      var v = parseInt(h.substr(i, 2), 16) / 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  function corTexto(fundo) {
    var l = luminancia(fundo);
    return (l + 0.05) / 0.05 >= 1.05 / (l + 0.05) ? '#0B0B0B' : '#FFFFFF';
  }

  var tela = null;
  function medir(texto, tamanho, peso) {
    try {
      if (!tela) tela = doc.createElement('canvas').getContext('2d');
      tela.font = (peso || 400) + ' ' + (tamanho || 12) + 'px "Inter Tight", system-ui, sans-serif';
      return tela.measureText(String(texto)).width;
    } catch (e) {
      return String(texto).length * (tamanho || 12) * 0.56;
    }
  }

  // Escala "redonda": passos de 1, 2, 2,5 ou 5 vezes uma potência de 10, com pouca sobra no topo.
  function escala(max, inteiro, divisoes) {
    divisoes = divisoes || 4;
    if (!(max > 0)) max = inteiro ? divisoes : 1;
    var bruto = max / divisoes;
    var pot = Math.pow(10, Math.floor(Math.log(bruto) / Math.LN10));
    var melhor = null;
    [1, 2, 2.5, 5, 10, 20].forEach(function (f) {
      var passo = f * pot;
      if (inteiro && Math.abs(passo - Math.round(passo)) > 1e-9) return;
      if (passo < bruto * 0.7) return;
      var topo = Math.ceil(max / passo - 1e-9) * passo;
      var n = Math.round(topo / passo);
      if (n > divisoes + 2) return;
      var nota = [topo / max, Math.abs(n - divisoes)];
      if (!melhor || nota[0] < melhor.nota[0] - 1e-9 || (Math.abs(nota[0] - melhor.nota[0]) < 1e-9 && nota[1] < melhor.nota[1])) {
        melhor = { topo: topo, passo: passo, nota: nota };
      }
    });
    if (!melhor) melhor = { topo: Math.ceil(max), passo: Math.ceil(max) };
    var marcas = [];
    for (var v = 0; v <= melhor.topo + melhor.passo / 1000; v += melhor.passo) marcas.push(Math.round(v * 1000) / 1000);
    return { topo: melhor.topo, marcas: marcas };
  }

  // Coluna com a ponta de dados arredondada (4 px) e a base reta.
  function caminhoColuna(x, largura, base, topoY) {
    var r = Math.max(0, Math.min(4, largura / 2, base - topoY));
    return 'M' + r1(x) + ',' + r1(base) + 'V' + r1(topoY + r) +
      'A' + r + ',' + r + ' 0 0 1 ' + r1(x + r) + ',' + r1(topoY) +
      'H' + r1(x + largura - r) +
      'A' + r + ',' + r + ' 0 0 1 ' + r1(x + largura) + ',' + r1(topoY + r) +
      'V' + r1(base) + 'Z';
  }
  // Barra horizontal com a ponta direita arredondada.
  function caminhoBarra(x, y, comprimento, altura) {
    var r = Math.max(0, Math.min(4, altura / 2, comprimento));
    return 'M' + r1(x) + ',' + r1(y) + 'H' + r1(x + comprimento - r) +
      'A' + r + ',' + r + ' 0 0 1 ' + r1(x + comprimento) + ',' + r1(y + r) +
      'V' + r1(y + altura - r) +
      'A' + r + ',' + r + ' 0 0 1 ' + r1(x + comprimento - r) + ',' + r1(y + altura) +
      'H' + r1(x) + 'Z';
  }

  // Rótulos do eixo X sem encavalar: o primeiro e o último sempre; os do meio só se couberem.
  function eixoX(s, rotulos, cx, M, W, H) {
    var n = rotulos.length;
    if (!n) return;
    var larg = rotulos.map(function (r) { return medir(r, 12); });
    var maior = Math.max.apply(null, larg) + 14;
    var passo = Math.max(1, Math.ceil(n / Math.max(1, Math.floor((W - M.L - M.R) / maior))));
    function caixa(i) {
      if (n === 1) return { x: cx(0), ancora: 'middle', esq: cx(0) - larg[0] / 2, dir: cx(0) + larg[0] / 2 };
      if (i === 0) return { x: M.L, ancora: 'start', esq: M.L, dir: M.L + larg[i] };
      if (i === n - 1) return { x: W - M.R, ancora: 'end', esq: W - M.R - larg[i], dir: W - M.R };
      return { x: cx(i), ancora: 'middle', esq: cx(i) - larg[i] / 2, dir: cx(i) + larg[i] / 2 };
    }
    var escolhidos = [];
    for (var i = 0; i < n; i += passo) {
      var c = caixa(i);
      var ultimo = escolhidos[escolhidos.length - 1];
      if (!ultimo || c.esq >= ultimo.c.dir + 8) escolhidos.push({ i: i, c: c });
    }
    if (n > 1 && escolhidos[escolhidos.length - 1].i !== n - 1) {
      var fim = caixa(n - 1);
      while (escolhidos.length > 1 && escolhidos[escolhidos.length - 1].c.dir + 8 > fim.esq) escolhidos.pop();
      escolhidos.push({ i: n - 1, c: fim });
    }
    escolhidos.forEach(function (e) {
      s.appendChild(txt(rotulos[e.i], { x: r1(e.c.x), y: H - 8, 'text-anchor': e.c.ancora, class: 'g-eixo' }));
    });
  }

  /* ----------------------------------------------- área, dica e teclado */

  var registrados = [];

  // Monta a moldura comum: área com posição relativa, dica e região que anuncia ao leitor de tela.
  function moldura(area, cfg) {
    limpar(area);
    area.classList.add('grafico-area');
    area.classList.toggle('is-escuro', !!cfg.escuro);
    var dica = el('div', 'grafico-dica');
    dica.hidden = true;
    dica.setAttribute('aria-hidden', 'true');
    var aviso = el('p', 'visually-hidden');
    aviso.setAttribute('aria-live', 'polite');
    return { dica: dica, aviso: aviso };
  }

  function montarDica(dica, titulo, linhas) {
    limpar(dica);
    if (titulo) dica.appendChild(el('span', 'dica-titulo', titulo));
    linhas.forEach(function (l) {
      var linha = el('span', 'dica-linha');
      if (l.cor) {
        var chave = el('span', 'dica-chave' + (l.tracejada ? ' is-tracejada' : ''));
        chave.style.setProperty('--cor', l.cor);
        linha.appendChild(chave);
      }
      linha.appendChild(el('strong', null, l.valor));
      if (l.nome) linha.appendChild(el('span', 'dica-nome', l.nome));
      dica.appendChild(linha);
    });
    dica.hidden = false;
  }

  // Coloca a dica perto do ponto (em % da área), virando para o lado que tem espaço.
  function posicionarDica(dica, xPct, yPct) {
    dica.style.setProperty('--x', xPct + '%');
    dica.style.setProperty('--y', yPct + '%');
    dica.classList.toggle('is-esquerda', xPct > 62);
    dica.classList.toggle('is-baixo', yPct < 22);
  }

  function textoDaDica(titulo, linhas) {
    return [titulo].concat(linhas.map(function (l) { return (l.nome ? l.nome + ': ' : '') + l.valor; })).join('. ');
  }

  // Liga mouse e teclado a um gráfico cujos pontos são percorridos por índice (1D ou 2D).
  function ligarNavegacao(s, opcoes) {
    var atual = null;
    function ir(p) {
      atual = opcoes.limitar(p);
      opcoes.mostrar(atual, true);
    }
    s.addEventListener('pointermove', function (e) {
      var caixa = s.getBoundingClientRect();
      var p = opcoes.achar((e.clientX - caixa.left) * (opcoes.largura() / caixa.width),
                           (e.clientY - caixa.top) * (opcoes.largura() / caixa.width), e.target);
      if (p === null) { opcoes.esconder(); return; }
      atual = p;
      opcoes.mostrar(p, false);
    });
    s.addEventListener('pointerleave', function () { if (doc.activeElement !== s) opcoes.esconder(); });
    s.addEventListener('focus', function () { ir(atual === null ? opcoes.inicio() : atual); });
    s.addEventListener('blur', opcoes.esconder);
    s.addEventListener('keydown', function (e) {
      var mov = opcoes.tecla(e.key, atual === null ? opcoes.inicio() : atual);
      if (mov === undefined) return;
      e.preventDefault();
      if (mov === null) { opcoes.esconder(); return; }
      ir(mov);
    });
  }

  function registrar(area, desenhar, cfg) {
    var item = { area: area, desenhar: desenhar, ultima: 0, meia: !!cfg.meia, vivo: true };
    function largura() { return Math.max(240, Math.floor(area.clientWidth || 640)); }
    item.redesenhar = function (forcada) {
      var w = forcada || largura();
      if (!forcada && Math.abs(w - item.ultima) < 4) return;
      item.ultima = forcada ? 0 : w;
      desenhar(w);
    };
    if (window.ResizeObserver) {
      var pedido = 0;
      // Redesenha no quadro seguinte: mudar o tamanho dentro do aviso do ResizeObserver gera erro em laço.
      item.obs = new ResizeObserver(function () {
        if (pedido) return;
        pedido = window.requestAnimationFrame(function () {
          pedido = 0;
          // Aba escondida (largura zero): não redesenha à toa; volta a desenhar quando reaparecer.
          if (item.vivo && area.isConnected && area.clientWidth) item.redesenhar();
        });
      });
      item.obs.observe(area);
    }
    registrados.push(item);
    item.redesenhar();
    return item;
  }

  function soltarTodos(raiz) {
    registrados = registrados.filter(function (item) {
      var dentro = !raiz || raiz.contains(item.area);
      if (dentro || !item.area.isConnected) {
        item.vivo = false;
        if (item.obs) item.obs.disconnect();
        return false;
      }
      return true;
    });
  }

  // Antes de imprimir: redesenha na largura do papel A4 (o SVG escala se a pessoa mudar a orientação).
  var LARGURA_PAPEL = 700;
  window.addEventListener('beforeprint', function () {
    registrados.forEach(function (item) {
      if (item.vivo && item.area.isConnected) item.redesenhar(item.meia ? Math.floor((LARGURA_PAPEL - 16) / 2) : LARGURA_PAPEL);
    });
  });
  window.addEventListener('afterprint', function () {
    registrados.forEach(function (item) { if (item.vivo && item.area.isConnected) item.redesenhar(); });
  });

  function svgRaiz(w, h, cfg) {
    var s = svg('svg', {
      viewBox: '0 0 ' + w + ' ' + h, width: w, height: h, class: 'grafico-svg',
      role: 'img', tabindex: '0', 'aria-label': cfg.descricao || '', focusable: 'true'
    });
    return s;
  }

  function vazio(area, mensagem) {
    limpar(area);
    area.appendChild(el('p', 'grafico-vazio', mensagem || 'Nada no período.'));
  }

  /* ======================================================= 1. evolução */

  /**
   * Série no tempo: período atual (linha, área ou colunas) e, se houver, o anterior em cinza.
   * cfg: rotulos[], titulos[], atual[], anterior[]|null, titulosAnterior[], forma, fmt(v), fmtEixo(v),
   *      inteiro, media, rotuloMedia, unidade(v), cor, corAnterior, escuro, descricao, altura,
   *      nomeAtual, nomeAnterior.
   */
  function tempo(area, cfg) {
    var n = cfg.atual.length;
    var valores = cfg.atual.filter(function (v) { return v !== null && v !== undefined; });
    var algum = valores.some(function (v) { return v > 0; }) ||
      (cfg.anterior || []).some(function (v) { return v > 0; });
    if (!n || !algum) { vazio(area, cfg.vazio || 'Nada no período.'); return null; }

    function desenhar(W) {
      var partes = moldura(area, cfg);
      var H = cfg.altura || 280;
      var todos = valores.concat((cfg.anterior || []).filter(function (v) { return v !== null && v !== undefined; }));
      if (cfg.media) todos.push(cfg.media);
      var esc = escala(Math.max.apply(null, todos), cfg.inteiro, 4);
      var larguraEixo = Math.max.apply(null, esc.marcas.map(function (v) { return medir(cfg.fmtEixo(v), 12); }));
      var M = { L: Math.ceil(larguraEixo) + 14, R: 18, T: 34, B: 30 };
      var plotW = W - M.L - M.R, plotH = H - M.T - M.B;
      var banda = plotW / n;
      var base = M.T + plotH;
      function y(v) { return base - (v / esc.topo) * plotH; }
      function cx(i) { return M.L + banda * i + banda / 2; }

      var s = svgRaiz(W, H, cfg);

      // Grade horizontal (linhas finas, contínuas) e rótulos do eixo Y.
      esc.marcas.forEach(function (v) {
        s.appendChild(svg('line', { x1: M.L, x2: W - M.R, y1: r1(y(v)), y2: r1(y(v)), class: v === 0 ? 'g-base' : 'g-grade' }));
        s.appendChild(txt(cfg.fmtEixo(v), { x: M.L - 10, y: r1(y(v) + 4), 'text-anchor': 'end', class: 'g-eixo' }));
      });

      eixoX(s, cfg.rotulos, cx, M, W, H);

      var faixa = svg('rect', { x: 0, y: M.T, width: r1(banda), height: plotH, class: 'g-foco', visibility: 'hidden' });
      s.appendChild(faixa);

      // Média do período: linha de referência tracejada (o rótulo vai por cima das marcas, no fim).
      var ym = cfg.media ? r1(y(cfg.media)) : null;
      if (cfg.media) s.appendChild(svg('line', { x1: M.L, x2: W - M.R, y1: ym, y2: ym, class: 'g-referencia' }));

      // Período anterior: sempre linha, em cinza (é contexto, não o assunto).
      if (cfg.anterior) {
        var dAnt = '', abertoAnt = false;
        cfg.anterior.forEach(function (v, i) {
          if (v === null || v === undefined) { abertoAnt = false; return; }
          dAnt += (abertoAnt ? 'L' : 'M') + r1(cx(i)) + ',' + r1(y(v));
          abertoAnt = true;
        });
        if (n === 1 && cfg.anterior[0] !== null) dAnt = 'M' + r1(M.L) + ',' + r1(y(cfg.anterior[0])) + 'H' + r1(W - M.R);
        s.appendChild(svg('path', { d: dAnt, fill: 'none', stroke: cfg.corAnterior, 'stroke-width': 1.5,
          'stroke-linejoin': 'round', 'stroke-linecap': 'round', class: 'g-anterior' }));
      }

      // Período atual.
      var forma = cfg.forma || 'linha';
      if (forma === 'colunas') {
        var larg = Math.max(1, Math.min(24, banda - 2, banda * 0.72));
        cfg.atual.forEach(function (v, i) {
          if (!v) return;
          s.appendChild(svg('path', { d: caminhoColuna(cx(i) - larg / 2, larg, base, y(v)), fill: cfg.cor, class: 'g-marca' }));
        });
      } else {
        var d = '', aberto = false, inicioTrecho = null, area_ = '';
        var trechos = [];
        cfg.atual.forEach(function (v, i) {
          if (v === null || v === undefined) {
            if (aberto) trechos.push([inicioTrecho, i - 1]);
            aberto = false;
            return;
          }
          if (!aberto) inicioTrecho = i;
          d += (aberto ? 'L' : 'M') + r1(cx(i)) + ',' + r1(y(v));
          aberto = true;
        });
        if (aberto) trechos.push([inicioTrecho, n - 1]);
        if (n === 1) d = 'M' + r1(M.L) + ',' + r1(y(cfg.atual[0])) + 'H' + r1(W - M.R);
        if (forma === 'area') {
          trechos.forEach(function (t) {
            var p = 'M' + r1(cx(t[0])) + ',' + r1(base);
            for (var i = t[0]; i <= t[1]; i++) p += 'L' + r1(cx(i)) + ',' + r1(y(cfg.atual[i]));
            p += 'L' + r1(cx(t[1])) + ',' + r1(base) + 'Z';
            area_ += p;
          });
          if (n === 1) area_ = 'M' + r1(M.L) + ',' + r1(base) + 'V' + r1(y(cfg.atual[0])) + 'H' + r1(W - M.R) + 'V' + r1(base) + 'Z';
          s.appendChild(svg('path', { d: area_, fill: cfg.cor, class: 'g-lavagem' }));
        }
        s.appendChild(svg('path', { d: d, fill: 'none', stroke: cfg.cor, 'stroke-width': 2,
          'stroke-linejoin': 'round', 'stroke-linecap': 'round', class: 'g-linha' }));
        if (n <= 31) {
          cfg.atual.forEach(function (v, i) {
            if (v === null || v === undefined) return;
            s.appendChild(svg('circle', { cx: r1(cx(i)), cy: r1(y(v)), r: 3.5, fill: cfg.cor, class: 'g-ponto' }));
          });
        }
      }

      // Pico do período, anotado (como nos boletins): marcador + texto curto.
      var maior = -Infinity, iMaior = -1;
      cfg.atual.forEach(function (v, i) { if (v !== null && v !== undefined && v > maior) { maior = v; iMaior = i; } });
      if (cfg.pico !== false && iMaior >= 0 && maior > 0 && n > 2) {
        var px = cx(iMaior), py = y(maior);
        var rotuloPico = 'Pico: ' + cfg.fmt(maior) + ' em ' + cfg.rotulos[iMaior];
        var wPico = medir(rotuloPico, 12, 600);
        var ancoraPico = px + wPico / 2 > W - M.R ? 'end' : px - wPico / 2 < M.L ? 'start' : 'middle';
        var tyPico = Math.max(14, py - 12);
        s.appendChild(svg('circle', { cx: r1(px), cy: r1(py), r: 5, class: 'g-pico', fill: cfg.cor }));
        s.appendChild(txt(rotuloPico, { x: r1(ancoraPico === 'end' ? Math.min(px + 6, W - M.R) : ancoraPico === 'start' ? Math.max(px - 6, M.L) : px),
          y: r1(tyPico), 'text-anchor': ancoraPico, class: 'g-rotulo-pico' }));
      }

      if (cfg.media) {
        // Rótulo da média no começo do gráfico se o pico está no fim (e vice-versa), com halo.
        var noFim = iMaior < n / 2;
        s.appendChild(txt(cfg.rotuloMedia, { x: noFim ? W - M.R : M.L + 6, y: ym - 7, 'text-anchor': noFim ? 'end' : 'start', class: 'g-rotulo-ref' }));
      }

      var mira = svg('line', { x1: 0, x2: 0, y1: M.T, y2: base, class: 'g-mira', visibility: 'hidden' });
      s.appendChild(mira);
      var marcaAtual = svg('circle', { r: 5, class: 'g-ponto-ativo', fill: cfg.cor, visibility: 'hidden' });
      s.appendChild(marcaAtual);

      area.appendChild(s);
      area.appendChild(partes.dica);
      area.appendChild(partes.aviso);

      function linhas(i) {
        var v = cfg.atual[i];
        var l = [{ cor: cfg.cor, valor: v === null || v === undefined ? '—' : cfg.fmt(v), nome: (cfg.unidade ? cfg.unidade(v) : '') }];
        if (cfg.anterior) {
          var a = cfg.anterior[i];
          l.push({ cor: cfg.corAnterior, valor: a === null || a === undefined ? '—' : cfg.fmt(a),
            nome: cfg.titulosAnterior ? cfg.titulosAnterior[i] : 'no período anterior' });
          if (v !== null && v !== undefined && a) {
            var pct = Math.round(((v - a) / a) * 100);
            l.push({ valor: (pct > 0 ? '+' : '') + pct + '%', nome: 'contra o período anterior' });
          }
        }
        return l;
      }

      ligarNavegacao(s, {
        largura: function () { return W; },
        inicio: function () { return iMaior >= 0 ? iMaior : n - 1; },
        limitar: function (i) { return Math.max(0, Math.min(n - 1, i)); },
        achar: function (x) {
          if (x < M.L || x > W - M.R) return null;
          return Math.max(0, Math.min(n - 1, Math.floor((x - M.L) / banda)));
        },
        tecla: function (k, i) {
          if (k === 'ArrowLeft') return i - 1;
          if (k === 'ArrowRight') return i + 1;
          if (k === 'Home') return 0;
          if (k === 'End') return n - 1;
          if (k === 'Escape') return null;
          return undefined;
        },
        mostrar: function (i, teclado) {
          var v = cfg.atual[i];
          if (forma === 'colunas') {
            faixa.setAttribute('x', r1(M.L + banda * i));
            faixa.setAttribute('visibility', 'visible');
            mira.setAttribute('visibility', 'hidden');
          } else {
            mira.setAttribute('x1', r1(cx(i)));
            mira.setAttribute('x2', r1(cx(i)));
            mira.setAttribute('visibility', 'visible');
          }
          if (forma !== 'colunas' && v !== null && v !== undefined) {
            marcaAtual.setAttribute('cx', r1(cx(i)));
            marcaAtual.setAttribute('cy', r1(y(v)));
            marcaAtual.setAttribute('visibility', 'visible');
          } else {
            marcaAtual.setAttribute('visibility', 'hidden');
          }
          var l = linhas(i);
          montarDica(partes.dica, cfg.titulos[i], l);
          posicionarDica(partes.dica, (cx(i) / W) * 100, ((v ? y(v) : base) / H) * 100);
          if (teclado) partes.aviso.textContent = textoDaDica(cfg.titulos[i], l);
        },
        esconder: function () {
          partes.dica.hidden = true;
          faixa.setAttribute('visibility', 'hidden');
          mira.setAttribute('visibility', 'hidden');
          marcaAtual.setAttribute('visibility', 'hidden');
        }
      });
    }
    return registrar(area, desenhar, cfg);
  }

  /* ================================================ 2. colunas empilhadas */

  /**
   * cfg: rotulos[], titulos[], grupos: [{nome, cor, valores[]}], modo: 'quantidade'|'proporcao',
   *      fmt(v), fmtEixo(v), descricao, altura.
   */
  function empilhado(area, cfg) {
    var n = cfg.rotulos.length;
    var totais = cfg.rotulos.map(function (_r, i) {
      return cfg.grupos.reduce(function (s, g) { return s + (g.valores[i] || 0); }, 0);
    });
    if (!n || !totais.some(function (t) { return t > 0; })) { vazio(area, cfg.vazio); return null; }
    var proporcao = cfg.modo === 'proporcao';

    function desenhar(W) {
      var partes = moldura(area, cfg);
      var H = cfg.altura || 240;
      var esc = proporcao ? { topo: 100, marcas: [0, 25, 50, 75, 100] } : escala(Math.max.apply(null, totais), true, 4);
      var fmtEixo = proporcao ? function (v) { return v + '%'; } : cfg.fmtEixo;
      var larguraEixo = Math.max.apply(null, esc.marcas.map(function (v) { return medir(fmtEixo(v), 12); }));
      var M = { L: Math.ceil(larguraEixo) + 14, R: 12, T: 12, B: 30 };
      var plotW = W - M.L - M.R, plotH = H - M.T - M.B;
      var banda = plotW / n;
      var base = M.T + plotH;
      function y(v) { return base - (v / esc.topo) * plotH; }
      function cx(i) { return M.L + banda * i + banda / 2; }
      var s = svgRaiz(W, H, cfg);

      esc.marcas.forEach(function (v) {
        s.appendChild(svg('line', { x1: M.L, x2: W - M.R, y1: r1(y(v)), y2: r1(y(v)), class: v === 0 ? 'g-base' : 'g-grade' }));
        s.appendChild(txt(fmtEixo(v), { x: M.L - 10, y: r1(y(v) + 4), 'text-anchor': 'end', class: 'g-eixo' }));
      });
      eixoX(s, cfg.rotulos, cx, M, W, H);

      var faixa = svg('rect', { x: 0, y: M.T, width: r1(banda), height: plotH, class: 'g-foco', visibility: 'hidden' });
      s.appendChild(faixa);

      var larg = Math.max(1, Math.min(24, banda - 2, banda * 0.72));
      cfg.rotulos.forEach(function (_r, i) {
        var total = totais[i];
        if (!total) return;
        var acumulado = 0;
        var ultimoComValor = -1;
        cfg.grupos.forEach(function (g, j) { if (g.valores[i]) ultimoComValor = j; });
        cfg.grupos.forEach(function (g, j) {
          var v = g.valores[i] || 0;
          if (!v) return;
          var valor = proporcao ? (v / total) * 100 : v;
          var y0 = y(acumulado), y1 = y(acumulado + valor);
          acumulado += valor;
          var x = cx(i) - larg / 2;
          // 2 px de vão entre os pedaços (sem borda desenhada).
          var topo = j === ultimoComValor ? y1 : y1 + 1;
          var fundo = acumulado - valor === 0 ? y0 : y0 - 1;
          if (fundo - topo < 0.5) return;
          var d = j === ultimoComValor ? caminhoColuna(x, larg, fundo, topo)
            : 'M' + r1(x) + ',' + r1(fundo) + 'V' + r1(topo) + 'H' + r1(x + larg) + 'V' + r1(fundo) + 'Z';
          s.appendChild(svg('path', { d: d, fill: g.cor, class: 'g-marca' }));
        });
      });

      area.appendChild(s);
      area.appendChild(partes.dica);
      area.appendChild(partes.aviso);

      function linhas(i) {
        var total = totais[i];
        var l = cfg.grupos.slice().reverse().map(function (g) {
          var v = g.valores[i] || 0;
          var pct = total ? Math.round((v / total) * 100) : 0;
          return { cor: g.cor, valor: proporcao ? pct + '%' : cfg.fmt(v), nome: g.nome + (proporcao ? ' (' + cfg.fmt(v) + ')' : '') };
        });
        l.push({ valor: cfg.fmt(total), nome: 'no total' });
        return l;
      }
      ligarNavegacao(s, {
        largura: function () { return W; },
        inicio: function () { return n - 1; },
        limitar: function (i) { return Math.max(0, Math.min(n - 1, i)); },
        achar: function (x) { return x < M.L || x > W - M.R ? null : Math.max(0, Math.min(n - 1, Math.floor((x - M.L) / banda))); },
        tecla: function (k, i) {
          return k === 'ArrowLeft' ? i - 1 : k === 'ArrowRight' ? i + 1 : k === 'Home' ? 0 : k === 'End' ? n - 1 : k === 'Escape' ? null : undefined;
        },
        mostrar: function (i, teclado) {
          faixa.setAttribute('x', r1(M.L + banda * i));
          faixa.setAttribute('visibility', 'visible');
          var l = linhas(i);
          montarDica(partes.dica, cfg.titulos[i], l);
          posicionarDica(partes.dica, (cx(i) / W) * 100, 30);
          if (teclado) partes.aviso.textContent = textoDaDica(cfg.titulos[i], l);
        },
        esconder: function () { partes.dica.hidden = true; faixa.setAttribute('visibility', 'hidden'); }
      });
    }
    return registrar(area, desenhar, cfg);
  }

  /* ====================================================== 3. barras */

  /**
   * Barras horizontais: o nome em cima, a barra embaixo e o número na ponta.
   * cfg: itens: [{rotulo, valor, cor?}], cor, fmt(v), total, unidade(v), descricao, meia.
   */
  function barras(area, cfg) {
    var itens = cfg.itens;
    var total = cfg.total || itens.reduce(function (s, it) { return s + it.valor; }, 0);
    if (!itens.length || !total) { vazio(area, cfg.vazio); return null; }

    function desenhar(W) {
      var partes = moldura(area, cfg);
      var ALT = cfg.espessura || 14, LINHA = 18, VAO = 12;
      var passoItem = LINHA + ALT + VAO;
      var H = itens.length * passoItem - VAO + 4;
      var max = Math.max.apply(null, itens.map(function (it) { return it.valor; })) || 1;
      var larguraValor = Math.max.apply(null, itens.map(function (it) { return medir(cfg.fmt(it.valor), 13, 600); })) + 10;
      var plotW = W - larguraValor - 2;
      var s = svgRaiz(W, H, cfg);
      var foco = svg('rect', { x: 0, y: 0, width: W, height: passoItem - VAO / 2, rx: 6, class: 'g-foco', visibility: 'hidden' });
      s.appendChild(foco);

      itens.forEach(function (it, i) {
        var y0 = i * passoItem;
        var nome = it.rotulo;
        var limite = W - 4;
        if (medir(nome, 13) > limite) {
          while (nome.length > 4 && medir(nome + '…', 13) > limite) nome = nome.slice(0, -1);
          nome = nome.trim() + '…';
        }
        s.appendChild(txt(nome, { x: 0, y: y0 + 13, class: 'g-nome' }));
        var comp = it.valor ? Math.max(3, (it.valor / max) * plotW) : 0;
        s.appendChild(svg('rect', { x: 0, y: y0 + LINHA, width: r1(plotW), height: ALT, rx: 3, class: 'g-trilho' }));
        if (comp) s.appendChild(svg('path', { d: caminhoBarra(0, y0 + LINHA, comp, ALT), fill: it.cor || cfg.cor, class: 'g-marca' }));
        s.appendChild(txt(cfg.fmt(it.valor), { x: r1(comp + 6), y: y0 + LINHA + ALT - 2, class: 'g-valor' }));
      });

      area.appendChild(s);
      area.appendChild(partes.dica);
      area.appendChild(partes.aviso);

      function linhas(i) {
        var it = itens[i];
        return [{ cor: it.cor || cfg.cor, valor: cfg.fmt(it.valor), nome: (cfg.unidade ? cfg.unidade(it.valor) + ', ' : '') +
          Math.round((it.valor / total) * 100) + '% do total' }];
      }
      ligarNavegacao(s, {
        largura: function () { return W; },
        inicio: function () { return 0; },
        limitar: function (i) { return Math.max(0, Math.min(itens.length - 1, i)); },
        achar: function (_x, yy) { var i = Math.floor(yy / passoItem); return i >= 0 && i < itens.length ? i : null; },
        tecla: function (k, i) {
          return k === 'ArrowUp' || k === 'ArrowLeft' ? i - 1 : k === 'ArrowDown' || k === 'ArrowRight' ? i + 1
            : k === 'Home' ? 0 : k === 'End' ? itens.length - 1 : k === 'Escape' ? null : undefined;
        },
        mostrar: function (i, teclado) {
          foco.setAttribute('y', r1(i * passoItem - 3));
          foco.setAttribute('visibility', 'visible');
          var l = linhas(i);
          montarDica(partes.dica, itens[i].rotulo, l);
          var comp = itens[i].valor ? Math.max(3, (itens[i].valor / max) * plotW) : 0;
          posicionarDica(partes.dica, Math.min(70, ((comp + 40) / W) * 100), ((i * passoItem + LINHA) / H) * 100);
          if (teclado) partes.aviso.textContent = textoDaDica(itens[i].rotulo, l);
        },
        esconder: function () { partes.dica.hidden = true; foco.setAttribute('visibility', 'hidden'); }
      });
    }
    return registrar(area, desenhar, cfg);
  }

  /* ======================================================= 4. rosca */

  /**
   * Parte do todo em rosca (até 6 fatias; o resto vira "Outros"). A legenda fica ao lado.
   * cfg: itens [{rotulo, valor, cor}], fmt(v), unidade(v), centro: {valor, rotulo}, descricao, meia.
   */
  function rosca(area, cfg) {
    var itens = cfg.itens.filter(function (it) { return it.valor > 0; });
    var total = itens.reduce(function (s, it) { return s + it.valor; }, 0);
    if (!total) { vazio(area, cfg.vazio); return null; }
    if (itens.length > 6) {
      var resto = itens.slice(5).reduce(function (s, it) { return s + it.valor; }, 0);
      itens = itens.slice(0, 5).concat([{ rotulo: 'Outros', valor: resto, cor: cfg.corOutros || '#9AA0A6' }]);
    }

    function desenhar(W) {
      var partes = moldura(area, cfg);
      var lado = Math.min(220, Math.max(150, Math.floor(W * 0.42)));
      var empilhar = W < 420;
      var H = lado;
      var raio = lado / 2 - 4, interno = raio * 0.62;
      var cxC = lado / 2, cyC = lado / 2;
      var s = svgRaiz(lado, H, cfg);
      s.classList.add('g-rosca');

      var angulo = -Math.PI / 2;
      var fatias = [];
      itens.forEach(function (it, i) {
        var a0 = angulo, a1 = angulo + (it.valor / total) * Math.PI * 2;
        angulo = a1;
        // vão de 2 px entre as fatias
        var vao = itens.length > 1 ? Math.min(0.02, (a1 - a0) / 4) : 0;
        var b0 = a0 + vao, b1 = a1 - vao;
        if (itens.length === 1) { b0 = -Math.PI / 2; b1 = b0 + Math.PI * 2 - 0.0001; }
        var grande = b1 - b0 > Math.PI ? 1 : 0;
        function p(r, a) { return r1(cxC + r * Math.cos(a)) + ',' + r1(cyC + r * Math.sin(a)); }
        var d = 'M' + p(raio, b0) + 'A' + r1(raio) + ',' + r1(raio) + ' 0 ' + grande + ' 1 ' + p(raio, b1) +
          'L' + p(interno, b1) + 'A' + r1(interno) + ',' + r1(interno) + ' 0 ' + grande + ' 0 ' + p(interno, b0) + 'Z';
        var fatia = svg('path', { d: d, fill: it.cor, class: 'g-marca g-fatia', 'data-i': i });
        s.appendChild(fatia);
        fatias.push(fatia);
      });
      if (cfg.centro) {
        s.appendChild(txt(cfg.centro.valor, { x: cxC, y: cyC + 2, 'text-anchor': 'middle', class: 'g-centro-valor' }));
        s.appendChild(txt(cfg.centro.rotulo, { x: cxC, y: cyC + 20, 'text-anchor': 'middle', class: 'g-centro-rotulo' }));
      }

      var caixa = el('div', 'rosca-caixa' + (empilhar ? ' is-empilhada' : ''));
      caixa.appendChild(s);
      var legenda = el('ul', 'legenda legenda-lista');
      itens.forEach(function (it) {
        var li = el('li');
        var chave = el('span', 'legenda-chave');
        chave.style.setProperty('--cor', it.cor);
        li.appendChild(chave);
        li.appendChild(el('span', 'legenda-nome', it.rotulo));
        li.appendChild(el('span', 'legenda-valor', cfg.fmt(it.valor) + ' (' + Math.round((it.valor / total) * 100) + '%)'));
        legenda.appendChild(li);
      });
      caixa.appendChild(legenda);
      area.appendChild(caixa);
      area.appendChild(partes.dica);
      area.appendChild(partes.aviso);

      var ativo = null;
      function linhas(i) {
        var it = itens[i];
        return [{ cor: it.cor, valor: cfg.fmt(it.valor), nome: (cfg.unidade ? cfg.unidade(it.valor) + ', ' : '') + Math.round((it.valor / total) * 100) + '% do total' }];
      }
      ligarNavegacao(s, {
        largura: function () { return lado; },
        inicio: function () { return 0; },
        limitar: function (i) { return (i + itens.length) % itens.length; },
        achar: function (_x, _y, alvo) {
          var i = alvo && alvo.getAttribute ? alvo.getAttribute('data-i') : null;
          return i === null ? null : Number(i);
        },
        tecla: function (k, i) {
          return k === 'ArrowLeft' || k === 'ArrowUp' ? i - 1 : k === 'ArrowRight' || k === 'ArrowDown' ? i + 1
            : k === 'Home' ? 0 : k === 'End' ? itens.length - 1 : k === 'Escape' ? null : undefined;
        },
        mostrar: function (i, teclado) {
          if (ativo !== null && fatias[ativo]) fatias[ativo].classList.remove('is-ativa');
          ativo = i;
          fatias[i].classList.add('is-ativa');
          var l = linhas(i);
          montarDica(partes.dica, itens[i].rotulo, l);
          var caixaS = s.getBoundingClientRect(), caixaA = area.getBoundingClientRect();
          var x = caixaA.width ? ((caixaS.left - caixaA.left + caixaS.width / 2) / caixaA.width) * 100 : 30;
          posicionarDica(partes.dica, x, 12);
          if (teclado) partes.aviso.textContent = textoDaDica(itens[i].rotulo, l);
        },
        esconder: function () {
          partes.dica.hidden = true;
          if (ativo !== null && fatias[ativo]) fatias[ativo].classList.remove('is-ativa');
          ativo = null;
        }
      });
    }
    return registrar(area, desenhar, cfg);
  }

  /* ============================================ 5. barra segmentada (alta) */

  /**
   * Um todo dividido em partes (até 6), na ordem dada. A parte mostra o % dentro quando cabe.
   * cfg: itens [{rotulo, valor, cor, texto}], fmt(v), unidade(v), descricao.
   */
  function segmentos(area, cfg) {
    var itens = cfg.itens;
    var total = itens.reduce(function (s, it) { return s + it.valor; }, 0);
    if (!total) { vazio(area, cfg.vazio); return null; }

    function desenhar(W) {
      var partes = moldura(area, cfg);
      var ALT = 28, H = ALT + 4;
      var s = svgRaiz(W, H, cfg);
      var visiveis = itens.filter(function (it) { return it.valor > 0; });
      var vaos = (visiveis.length - 1) * 2;
      var util = W - vaos;
      var x = 0;
      var blocos = [];
      itens.forEach(function (it, i) {
        if (!it.valor) return;
        var w = Math.max(2, (it.valor / total) * util);
        var b = svg('rect', { x: r1(x), y: 2, width: r1(w), height: ALT, rx: 4, fill: it.cor, class: 'g-marca g-bloco', 'data-i': i });
        s.appendChild(b);
        var pct = Math.round((it.valor / total) * 100) + '%';
        if (medir(pct, 13, 600) + 16 <= w) {
          s.appendChild(txt(pct, { x: r1(x + 8), y: 2 + ALT / 2 + 5, class: 'g-dentro', fill: corTexto(it.cor) }));
        }
        blocos.push({ i: i, x: x, w: w, el: b });
        x += w + 2;
      });
      area.appendChild(s);

      var legenda = el('ul', 'legenda legenda-linha');
      itens.forEach(function (it) {
        var li = el('li');
        var chave = el('span', 'legenda-chave');
        chave.style.setProperty('--cor', it.cor);
        li.appendChild(chave);
        li.appendChild(el('span', 'legenda-nome', it.rotulo));
        li.appendChild(el('span', 'legenda-valor', cfg.fmt(it.valor)));
        legenda.appendChild(li);
      });
      area.appendChild(legenda);
      area.appendChild(partes.dica);
      area.appendChild(partes.aviso);

      var ativo = null;
      ligarNavegacao(s, {
        largura: function () { return W; },
        inicio: function () { return 0; },
        limitar: function (k) { return Math.max(0, Math.min(blocos.length - 1, k)); },
        achar: function (xx) {
          for (var k = 0; k < blocos.length; k++) if (xx >= blocos[k].x - 1 && xx <= blocos[k].x + blocos[k].w + 1) return k;
          return null;
        },
        tecla: function (k, i) {
          return k === 'ArrowLeft' ? i - 1 : k === 'ArrowRight' ? i + 1 : k === 'Home' ? 0 : k === 'End' ? blocos.length - 1 : k === 'Escape' ? null : undefined;
        },
        mostrar: function (k, teclado) {
          if (ativo !== null) blocos[ativo].el.classList.remove('is-ativa');
          ativo = k;
          blocos[k].el.classList.add('is-ativa');
          var it = itens[blocos[k].i];
          var l = [{ cor: it.cor, valor: cfg.fmt(it.valor), nome: (cfg.unidade ? cfg.unidade(it.valor) + ', ' : '') + Math.round((it.valor / total) * 100) + '% do total' }];
          montarDica(partes.dica, it.rotulo, l);
          posicionarDica(partes.dica, ((blocos[k].x + blocos[k].w / 2) / W) * 100, 20);
          if (teclado) partes.aviso.textContent = textoDaDica(it.rotulo, l);
        },
        esconder: function () {
          partes.dica.hidden = true;
          if (ativo !== null && blocos[ativo]) blocos[ativo].el.classList.remove('is-ativa');
          ativo = null;
        }
      });
    }
    return registrar(area, desenhar, cfg);
  }

  /* ========================================================= 6. funil */

  /**
   * Etapas em barras do mesmo ponto de partida; entre elas, quantos seguiram.
   * cfg: etapas [{rotulo, valor, cor}], fmt(v), descricao.
   */
  function funil(area, cfg) {
    var etapas = cfg.etapas;
    var primeiro = etapas[0] ? etapas[0].valor : 0;
    if (!primeiro) { vazio(area, cfg.vazio); return null; }

    function desenhar(W) {
      var partes = moldura(area, cfg);
      var ALT = 22, LINHA = 20, ENTRE = 26;
      var passo = LINHA + ALT + ENTRE;
      var H = etapas.length * passo - ENTRE + 4;
      var larguraValor = Math.max.apply(null, etapas.map(function (e) { return medir(cfg.fmt(e.valor), 14, 650); })) + 12;
      var plotW = W - larguraValor;
      var s = svgRaiz(W, H, cfg);
      var foco = svg('rect', { x: 0, y: 0, width: W, height: LINHA + ALT + 6, rx: 6, class: 'g-foco', visibility: 'hidden' });
      s.appendChild(foco);
      etapas.forEach(function (e, i) {
        var y0 = i * passo;
        s.appendChild(txt(e.rotulo, { x: 0, y: y0 + 14, class: 'g-nome' }));
        var pctTotal = Math.round((e.valor / primeiro) * 100) + '% dos pedidos';
        if (i > 0) s.appendChild(txt(pctTotal, { x: W, y: y0 + 14, 'text-anchor': 'end', class: 'g-eixo' }));
        var comp = e.valor ? Math.max(3, (e.valor / primeiro) * plotW) : 0;
        s.appendChild(svg('rect', { x: 0, y: y0 + LINHA, width: r1(plotW), height: ALT, rx: 4, class: 'g-trilho' }));
        if (comp) s.appendChild(svg('path', { d: caminhoBarra(0, y0 + LINHA, comp, ALT), fill: e.cor, class: 'g-marca' }));
        s.appendChild(txt(cfg.fmt(e.valor), { x: r1(comp + 8), y: y0 + LINHA + ALT / 2 + 5, class: 'g-valor g-valor-forte' }));
        if (i < etapas.length - 1) {
          var prox = etapas[i + 1].valor;
          var seguiu = e.valor ? Math.round((prox / e.valor) * 100) : 0;
          var yS = y0 + LINHA + ALT + ENTRE / 2 + 4;
          s.appendChild(svg('path', { d: 'M8,' + (y0 + LINHA + ALT + 4) + 'v' + (ENTRE - 8), class: 'g-conector' }));
          s.appendChild(txt(e.valor ? seguiu + '% seguiram' : '—', { x: 16, y: yS, class: 'g-seguiram' }));
        }
      });
      area.appendChild(s);
      area.appendChild(partes.dica);
      area.appendChild(partes.aviso);

      function linhas(i) {
        var e = etapas[i];
        var l = [{ cor: e.cor, valor: cfg.fmt(e.valor), nome: Math.round((e.valor / primeiro) * 100) + '% dos pedidos' }];
        if (i > 0 && etapas[i - 1].valor) {
          l.push({ valor: Math.round((e.valor / etapas[i - 1].valor) * 100) + '%', nome: 'de quem estava em "' + etapas[i - 1].rotulo + '"' });
        }
        return l;
      }
      ligarNavegacao(s, {
        largura: function () { return W; },
        inicio: function () { return 0; },
        limitar: function (i) { return Math.max(0, Math.min(etapas.length - 1, i)); },
        achar: function (_x, yy) { var i = Math.floor(yy / passo); return i >= 0 && i < etapas.length ? i : null; },
        tecla: function (k, i) {
          return k === 'ArrowUp' || k === 'ArrowLeft' ? i - 1 : k === 'ArrowDown' || k === 'ArrowRight' ? i + 1
            : k === 'Home' ? 0 : k === 'End' ? etapas.length - 1 : k === 'Escape' ? null : undefined;
        },
        mostrar: function (i, teclado) {
          foco.setAttribute('y', r1(i * passo - 3));
          foco.setAttribute('visibility', 'visible');
          var l = linhas(i);
          montarDica(partes.dica, etapas[i].rotulo, l);
          var comp = (etapas[i].valor / primeiro) * plotW;
          posicionarDica(partes.dica, Math.min(68, ((comp + 50) / W) * 100), ((i * passo + LINHA) / H) * 100);
          if (teclado) partes.aviso.textContent = textoDaDica(etapas[i].rotulo, l);
        },
        esconder: function () { partes.dica.hidden = true; foco.setAttribute('visibility', 'hidden'); }
      });
    }
    return registrar(area, desenhar, cfg);
  }

  /* ===================================================== 7. mapa de calor */

  /**
   * Grade dia da semana x hora. Mais pedidos = azul mais escuro; zero = cinza bem claro.
   * cfg: linhas[] (nomes dos dias), valores[7][24], rampa[] (do claro ao escuro), corZero,
   *      fmt(v), unidade(v), descricao.
   */
  function mapaCalor(area, cfg) {
    var max = 0;
    cfg.valores.forEach(function (l) { l.forEach(function (v) { if (v > max) max = v; }); });
    if (!max) { vazio(area, cfg.vazio); return null; }
    var nL = cfg.valores.length, nC = cfg.valores[0].length;

    function cor(v) {
      if (!v) return cfg.corZero;
      var k = Math.min(cfg.rampa.length - 1, Math.floor((v / max) * cfg.rampa.length - 1e-9));
      return cfg.rampa[Math.max(0, k)];
    }

    function desenhar(W) {
      var partes = moldura(area, cfg);
      var curtos = cfg.linhas.map(function (d) { return d.slice(0, 3); });
      var larguraNome = Math.max.apply(null, curtos.map(function (d) { return medir(d, 12); })) + 10;
      var celula = Math.max(8, Math.min(56, (W - larguraNome) / nC));      // largura da célula
      var alturaCel = Math.max(12, Math.min(28, celula));
      var vao = celula > 14 ? 2 : 1;
      var topo = 4, baixo = 22;
      var H = topo + nL * alturaCel + baixo;
      var largura = larguraNome + nC * celula;
      var s = svgRaiz(Math.max(W, largura), H, cfg);
      cfg.linhas.forEach(function (_d, i) {
        s.appendChild(txt(curtos[i], { x: 0, y: r1(topo + i * alturaCel + alturaCel / 2 + 4), class: 'g-eixo' }));
      });
      for (var h = 0; h < nC; h += 3) {
        s.appendChild(txt(h + 'h', { x: r1(larguraNome + h * celula + celula / 2), y: H - 6, 'text-anchor': 'middle', class: 'g-eixo' }));
      }
      cfg.valores.forEach(function (linha, i) {
        linha.forEach(function (v, j) {
          s.appendChild(svg('rect', {
            x: r1(larguraNome + j * celula + vao / 2), y: r1(topo + i * alturaCel + vao / 2),
            width: r1(celula - vao), height: r1(alturaCel - vao), rx: Math.min(4, alturaCel / 5), fill: cor(v), class: 'g-celula'
          }));
        });
      });
      var marca = svg('rect', { width: r1(celula), height: r1(alturaCel), rx: Math.min(5, alturaCel / 4), class: 'g-celula-ativa', visibility: 'hidden' });
      s.appendChild(marca);
      area.appendChild(s);

      var legenda = el('div', 'legenda-escala');
      legenda.appendChild(el('span', null, 'Nenhum'));
      var amostra = el('span', 'legenda-chave');
      amostra.style.setProperty('--cor', cfg.corZero);
      legenda.appendChild(amostra);
      legenda.appendChild(el('span', null, 'Menos'));
      cfg.rampa.forEach(function (c) {
        var k = el('span', 'legenda-chave');
        k.style.setProperty('--cor', c);
        legenda.appendChild(k);
      });
      legenda.appendChild(el('span', null, 'Mais (até ' + cfg.fmt(max) + ')'));
      area.appendChild(legenda);
      area.appendChild(partes.dica);
      area.appendChild(partes.aviso);

      function titulo(p) { return cfg.linhas[p[0]] + ', das ' + p[1] + 'h às ' + (p[1] + 1) + 'h'; }
      ligarNavegacao(s, {
        largura: function () { return Math.max(W, largura); },
        inicio: function () {
          var melhor = [0, 0];
          cfg.valores.forEach(function (l, i) { l.forEach(function (v, j) { if (v > cfg.valores[melhor[0]][melhor[1]]) melhor = [i, j]; }); });
          return melhor;
        },
        limitar: function (p) { return [Math.max(0, Math.min(nL - 1, p[0])), Math.max(0, Math.min(nC - 1, p[1]))]; },
        achar: function (x, y) {
          var j = Math.floor((x - larguraNome) / celula), i = Math.floor((y - topo) / alturaCel);
          return i >= 0 && i < nL && j >= 0 && j < nC ? [i, j] : null;
        },
        tecla: function (k, p) {
          if (k === 'ArrowLeft') return [p[0], p[1] - 1];
          if (k === 'ArrowRight') return [p[0], p[1] + 1];
          if (k === 'ArrowUp') return [p[0] - 1, p[1]];
          if (k === 'ArrowDown') return [p[0] + 1, p[1]];
          if (k === 'Home') return [p[0], 0];
          if (k === 'End') return [p[0], nC - 1];
          if (k === 'Escape') return null;
          return undefined;
        },
        mostrar: function (p, teclado) {
          var v = cfg.valores[p[0]][p[1]];
          marca.setAttribute('x', r1(larguraNome + p[1] * celula));
          marca.setAttribute('y', r1(topo + p[0] * alturaCel));
          marca.setAttribute('visibility', 'visible');
          var l = [{ cor: cor(v), valor: cfg.fmt(v), nome: cfg.unidade ? cfg.unidade(v) : '' }];
          montarDica(partes.dica, titulo(p), l);
          var larguraTotal = Math.max(W, largura);
          posicionarDica(partes.dica, ((larguraNome + p[1] * celula + celula / 2) / larguraTotal) * 100, ((topo + p[0] * alturaCel) / H) * 100);
          if (teclado) partes.aviso.textContent = textoDaDica(titulo(p), l);
        },
        esconder: function () { partes.dica.hidden = true; marca.setAttribute('visibility', 'hidden'); }
      });
    }
    return registrar(area, desenhar, cfg);
  }

  /* ======================================================= 8. faísca */

  // Minigráfico de tendência para os números do topo: linha cinza, ponto final na cor de destaque.
  function faisca(valores, cor) {
    var W = 96, H = 28, P = 3;
    var limpos = valores.map(function (v) { return v === null || v === undefined ? 0 : v; });
    var max = Math.max.apply(null, limpos.concat([0])), min = Math.min.apply(null, limpos.concat([0]));
    var s = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, class: 'faisca', 'aria-hidden': 'true', focusable: 'false' });
    if (limpos.length < 2 || max === min) {
      s.appendChild(svg('line', { x1: P, x2: W - P, y1: H - P, y2: H - P, class: 'faisca-linha' }));
      return s;
    }
    function x(i) { return P + (i / (limpos.length - 1)) * (W - P * 2); }
    function y(v) { return H - P - ((v - min) / (max - min)) * (H - P * 2); }
    var d = limpos.map(function (v, i) { return (i ? 'L' : 'M') + r1(x(i)) + ',' + r1(y(v)); }).join('');
    s.appendChild(svg('path', { d: d, class: 'faisca-linha' }));
    s.appendChild(svg('circle', { cx: r1(x(limpos.length - 1)), cy: r1(y(limpos[limpos.length - 1])), r: 3, fill: cor, class: 'faisca-ponto' }));
    return s;
  }

  window.Graficos = {
    tempo: tempo,
    empilhado: empilhado,
    barras: barras,
    rosca: rosca,
    segmentos: segmentos,
    funil: funil,
    mapaCalor: mapaCalor,
    faisca: faisca,
    corTexto: corTexto,
    soltarTodos: soltarTodos,
    medir: medir
  };
})();
