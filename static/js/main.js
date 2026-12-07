// Sajilo Pack: small enhancements. Every feature also works WITHOUT JavaScript
// (forms submit normally); this file only makes things smoother.
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  // ---------- Toast messages ----------
  function toast(message, kind) {
    var area = document.getElementById("toast-area");
    if (!area) return;
    var item = document.createElement("p");
    item.className = "toast toast-" + (kind || "success");
    item.textContent = message;
    area.appendChild(item);
    setTimeout(function () { item.classList.add("toast-hide"); }, 2600);
    setTimeout(function () { item.remove(); }, 3100);
  }

  function setCartCount(count) {
    document.querySelectorAll("[data-cart-count]").forEach(function (badge) {
      badge.textContent = count;
      badge.hidden = !count;
      badge.classList.remove("bump");
      void badge.offsetWidth; // restart the animation
      badge.classList.add("bump");
    });
  }

  // ---------- Add to cart without leaving the page ----------
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form.matches("[data-add-to-cart]") || !window.fetch) return;
    event.preventDefault();
    var button = form.querySelector("[type=submit]");
    if (button) button.disabled = true;

    fetch(form.action, {
      method: "POST",
      body: new FormData(form),
      headers: { "X-Requested-With": "fetch" },
      credentials: "same-origin"
    })
      .then(function (response) { return response.json(); })
      .then(function (data) {
        toast(data.message, data.ok ? "success" : "error");
        if (data.ok) setCartCount(data.count);
      })
      .catch(function () { form.submit(); }) // fall back to a normal post
      .finally(function () { if (button) button.disabled = false; });
  });

  // ---------- Confirm dangerous actions ----------
  document.addEventListener("submit", function (event) {
    var message = event.target.getAttribute("data-confirm");
    if (message && !window.confirm(message)) event.preventDefault();
  });

  document.addEventListener("click", function (event) {
    // Quantity stepper on the product page: [-] [ 3 ] [+]
    var step = event.target.closest("[data-step]");
    if (step) {
      var input = step.closest("[data-stepper]").querySelector("input");
      var min = parseInt(input.min || "1", 10);
      var max = parseInt(input.max || "10000", 10);
      var value = (parseInt(input.value, 10) || min) + parseInt(step.dataset.step, 10);
      input.value = Math.min(Math.max(value, min), max);
      return;
    }

    // "Copy" buttons: <button data-copy="text" data-copied="Copied!">
    var copy = event.target.closest("[data-copy]");
    if (copy && navigator.clipboard) {
      navigator.clipboard.writeText(copy.dataset.copy).then(function () {
        var label = copy.querySelector("[data-copy-label]");
        if (!label) return;
        var original = label.textContent;
        label.textContent = copy.dataset.copied;
        setTimeout(function () { label.textContent = original; }, 2000);
      });
      return;
    }

    // Print button on the order slip
    if (event.target.closest("[data-print]")) window.print();
  });

  // ---------- Submit forms automatically when a choice changes ----------
  document.addEventListener("change", function (event) {
    var el = event.target;
    if (el.matches("[data-autosubmit]") || el.matches("[data-autosubmit-change]")) {
      el.form.requestSubmit ? el.form.requestSubmit() : el.form.submit();
    }
    // Checkout: show the delivery fee for the chosen area (display only;
    // the server always calculates the real fee).
    if (el.name === "area" && el.closest("[data-checkout]")) updateCheckoutTotal(el);
  });

  function formatRupees(amount, currency) {
    return currency + " " + Number(amount).toLocaleString("en-US");
  }

  function updateCheckoutTotal(radio) {
    var feeCell = document.querySelector("[data-fee-display]");
    var totalCell = document.querySelector("[data-total-display]");
    var subtotalCell = document.querySelector("[data-subtotal]");
    if (!feeCell || !totalCell || !subtotalCell) return;
    var currency = feeCell.dataset.currency;
    var free = feeCell.dataset.free === "1";
    var fee = free ? 0 : parseInt(radio.dataset.fee, 10) || 0;
    var subtotal = parseInt(subtotalCell.dataset.subtotal, 10) || 0;
    feeCell.textContent = fee ? formatRupees(fee, currency) : feeCell.dataset.freeText;
    totalCell.textContent = formatRupees(subtotal + fee, currency);
  }

  var checked = document.querySelector("[data-checkout] input[name=area]:checked");
  if (checked) updateCheckoutTotal(checked);
})();
