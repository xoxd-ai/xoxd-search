// search.xoxd.ai preferences: the Copy button beside "Save these settings as a
// link". The link itself is a read-only field the server renders, so it works
// with scripts off. This script shows the button, selects the field on focus
// and copies it. It makes no request.
(() => {
  "use strict";
  const field = document.getElementById("xoxd-save-link");
  const button = document.getElementById("xoxd-save-link-copy");
  if (!field || !button) return;

  field.addEventListener("focus", () => field.select());
  if (!navigator.clipboard?.writeText) return; // no clipboard: the field stays selectable

  const label = button.textContent;
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(field.value);
      button.textContent = button.dataset.copiedText || label;
      setTimeout(() => {
        button.textContent = label;
      }, 2000);
    } catch (_err) {
      field.focus();
    }
  });
})();
