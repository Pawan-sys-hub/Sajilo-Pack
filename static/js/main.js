// Sajilo Pack: small helpers. The site works without JavaScript;
// this only adds conveniences.

// "Copy link" buttons: <button data-copy="URL" data-copied="Copied!">
document.addEventListener("click", function (event) {
  var button = event.target.closest("[data-copy]");
  if (!button || !navigator.clipboard) return;

  navigator.clipboard.writeText(button.dataset.copy).then(function () {
    var label = button.querySelector("[data-copy-label]");
    if (label) {
      var original = label.textContent;
      label.textContent = button.dataset.copied;
      setTimeout(function () { label.textContent = original; }, 2000);
    }
  });
});
