/* toast.js — the page's one message box (DV.PAGEFAULTS).

   Four kinds. `error`: something was asked and did not happen. It stays until it is dismissed or
   a newer message replaces it (it used to leave after 3 s, before a reason could be read), and it
   is an alert to a screen reader. `success`, `info` (something is running, or was called off:
   neither good nor bad) and `warning` say so once and leave by themselves. The mark before the
   words is the shape that tells a failure from the rest without its colour (widgets_extra.css). */
(function () {
    "use strict";

    const LEAVES_AFTER_MS = 3000;
    let leaving = null;

    function hide() {
        clearTimeout(leaving);
        document.getElementById("toast")?.classList.remove("show");
    }

    window.showToast = function (message, type = "success", transport = null) {
        const toast = document.getElementById("toast");
        if (!toast) return;
        const failed = type === "error";
        clearTimeout(leaving);   // an older message's timer never closes this one
        // Role and visibility first: a screen reader announces the words as they arrive.
        toast.setAttribute("role", failed ? "alert" : "status");
        toast.className = `toast ${type} show`;
        toast.replaceChildren(message, ...(transport ? [window.uiEl("span", "toast-transport", transport)] : []));
        if (failed) {
            const dismiss = window.uiEl("button", "toast-dismiss", null,
                { type: "button", "aria-label": "Dismiss", title: "Dismiss" });
            dismiss.addEventListener("click", hide);
            toast.append(dismiss);
        } else {
            leaving = setTimeout(hide, LEAVES_AFTER_MS);
        }
    };
})();
