"use strict";
(() => {
  let highlighted;
  function reveal(target) {
    for (let node = target; node; node = node.parentElement) {
      if (node.tagName === "DETAILS") node.open = true;
    }
    highlighted?.classList.remove("report-target");
    highlighted = target;
    target.classList.add("report-target");
    if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
    target.focus({preventScroll:true});
    target.scrollIntoView({block:"start"});
  }

  function followHash() {
    const target = document.getElementById(location.hash.slice(1));
    if (target) reveal(target);
  }

  document.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button !== 0 ||
        event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const href = link.getAttribute("href");
    if (!href.startsWith("#")) return;
    const target = document.getElementById(href.slice(1));
    if (!target) return;
    event.preventDefault();
    // Same-document fragment navigation from a sandboxed blob may initiate a new load.
    reveal(target);
    if (window.parent === window && location.hash !== href) {
      try { history.pushState(null, "", href); } catch { /* Local-file history varies by browser. */ }
    }
  });
  window.addEventListener("hashchange", followHash);
  if (location.hash) followHash();
})();
