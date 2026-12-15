(function () {
  "use strict";
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  var brl = function (c) { return (c / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" }); };
  var soDigitos = function (s) { return String(s || "").replace(/\D/g, ""); };

  // Envio automático de filtros, ordenação e quantidades
  document.querySelectorAll("[data-auto-submit]").forEach(function (el) {
    el.addEventListener("change", function () { el.form && el.form.requestSubmit ? el.form.requestSubmit() : el.form.submit(); });
  });

  // Botões + e − de quantidade
  document.querySelectorAll("[data-qtd]").forEach(function (box) {
    var input = box.querySelector("input");
    var mudar = function (d) {
      var min = parseInt(input.min || "0", 10), max = parseInt(input.max || "999", 10);
      var v = Math.min(max, Math.max(min, (parseInt(input.value, 10) || 0) + d));
      if (String(v) !== input.value) { input.value = v; input.dispatchEvent(new Event("change", { bubbles: true })); }
    };
    box.querySelector("[data-menos]").addEventListener("click", function () { mudar(-1); });
    box.querySelector("[data-mais]").addEventListener("click", function () { mudar(1); });
  });

  // Máscara de CEP
  document.querySelectorAll("[data-cep]").forEach(function (el) {
    el.addEventListener("input", function () {
      var d = soDigitos(el.value).slice(0, 8);
      el.value = d.length > 5 ? d.slice(0, 5) + "-" + d.slice(5) : d;
    });
  });

  function cotar(cep, extra) {
    var corpo = Object.assign({ cep: cep }, extra || {});
    return fetch("/api/frete", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf, "Accept": "application/json" },
      body: JSON.stringify(corpo)
    }).then(function (r) { return r.json(); });
  }

  // Simulação de frete na página do produto
  document.querySelectorAll("[data-frete]").forEach(function (form) {
    var saida = form.querySelector("[data-resultado]");
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var cep = soDigitos(form.cep.value);
      if (cep.length !== 8) { saida.textContent = "Digite um CEP com 8 números."; return; }
      var qtd = document.getElementById("quantidade");
      saida.textContent = "Calculando…";
      cotar(cep, { produto_id: form.dataset.produto, quantidade: qtd ? qtd.value : 1 }).then(function (d) {
        saida.textContent = "";
        if (d.erro) { saida.textContent = d.erro; return; }
        if (!d.opcoes.length) { saida.textContent = "Não encontramos opções automáticas para esse CEP. Fale com a gente pelo WhatsApp."; return; }
        d.opcoes.forEach(function (o) {
          var linha = document.createElement("div");
          var a = document.createElement("span"), b = document.createElement("strong"), n = document.createElement("strong");
          n.textContent = o.nome; a.appendChild(n);
          if (o.prazo) a.appendChild(document.createTextNode(" · " + o.prazo));
          b.textContent = o.valor ? brl(o.valor) : "Grátis";
          linha.appendChild(a); linha.appendChild(b); saida.appendChild(linha);
        });
      }).catch(function () { saida.textContent = "Não foi possível calcular agora."; });
    });
  });

  // Checkout: endereço pelo ViaCEP, opções de entrega e total
  var checkout = document.querySelector("[data-checkout]");
  if (checkout) {
    var cepInput = checkout.querySelector("[data-cep-checkout]");
    var caixa = checkout.querySelector("[data-opcoes-entrega]");
    var subtotal = parseInt(checkout.dataset.subtotal, 10), desconto = parseInt(checkout.dataset.desconto, 10);
    var opcoes = {}, ultimoCep = "";

    var atualizarTotal = function () {
      var marcada = checkout.querySelector('input[name="entrega"]:checked');
      var pag = checkout.querySelector('input[name="pagamento"]:checked');
      var desc = pag && pag.value.indexOf("pix") === 0 ? desconto : 0;
      var frete = marcada ? opcoes[marcada.value] : null;
      checkout.querySelector("[data-frete-valor]").textContent = frete == null ? "—" : (frete ? brl(frete) : "Grátis");
      checkout.querySelector("[data-total]").textContent = brl(subtotal - desc + (frete || 0));
    };
    checkout.addEventListener("change", function (ev) {
      if (ev.target.name === "entrega" || ev.target.name === "pagamento") atualizarTotal();
    });

    var carregar = function () {
      var cep = soDigitos(cepInput.value);
      if (cep.length !== 8 || cep === ultimoCep) return;
      ultimoCep = cep;
      fetch("https://viacep.com.br/ws/" + cep + "/json/").then(function (r) { return r.json(); }).then(function (d) {
        if (d.erro) return;
        checkout.querySelectorAll("[data-campo]").forEach(function (el) {
          if (!el.value && d[el.dataset.campo]) el.value = d[el.dataset.campo];
        });
      }).catch(function () {});
      caixa.textContent = "Calculando opções…";
      cotar(cep).then(function (d) {
        caixa.textContent = "";
        opcoes = {};
        if (d.erro || !d.opcoes.length) {
          caixa.textContent = d.erro || "Não há opções automáticas para esse CEP. Fale com a gente pelo WhatsApp.";
          atualizarTotal(); return;
        }
        var sel = caixa.dataset.selecionada;
        d.opcoes.forEach(function (o, i) {
          opcoes[o.id] = o.valor;
          var label = document.createElement("label"); label.className = "opcao";
          var input = document.createElement("input");
          input.type = "radio"; input.name = "entrega"; input.value = o.id; input.required = true;
          input.checked = sel ? sel === o.id : i === 0;
          var texto = document.createElement("span"), nome = document.createElement("strong");
          nome.textContent = o.nome; texto.appendChild(nome);
          if (o.prazo) { texto.appendChild(document.createElement("br")); var p = document.createElement("span"); p.className = "muted"; p.style.fontSize = "14px"; p.textContent = o.prazo; texto.appendChild(p); }
          var valor = document.createElement("span"); valor.className = "valor"; valor.textContent = o.valor ? brl(o.valor) : "Grátis";
          label.appendChild(input); label.appendChild(texto); label.appendChild(valor);
          caixa.appendChild(label);
        });
        atualizarTotal();
      }).catch(function () { caixa.textContent = "Não foi possível calcular o frete agora. Tente de novo."; ultimoCep = ""; });
    };
    cepInput.addEventListener("input", carregar);
    cepInput.addEventListener("blur", carregar);
    carregar();
    atualizarTotal();
  }

  // Copiar código PIX
  document.querySelectorAll("[data-copiar]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var alvo = document.querySelector(btn.dataset.copiar);
      navigator.clipboard.writeText(alvo.textContent.trim()).then(function () {
        var t = btn.textContent; btn.textContent = "Copiado!";
        setTimeout(function () { btn.textContent = t; }, 2000);
      });
    });
  });

  // Acompanha o pagamento PIX e recarrega quando confirmar
  var acompanhar = document.querySelector("[data-acompanhar]");
  if (acompanhar) {
    var tentativas = 0;
    var verificar = function () {
      if (++tentativas > 120 || document.hidden) { setTimeout(verificar, 10000); return; }
      fetch(acompanhar.dataset.acompanhar, { headers: { "Accept": "application/json" } })
        .then(function (r) { return r.json(); })
        .then(function (d) { if (d.status !== "aguardando_pagamento") location.reload(); else setTimeout(verificar, 5000); })
        .catch(function () { setTimeout(verificar, 10000); });
    };
    setTimeout(verificar, 5000);
  }
})();
