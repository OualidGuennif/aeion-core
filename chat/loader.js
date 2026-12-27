// Added to Open WebUI: the way to the pages, in its sidebar, open or closed.
"use strict";
const book = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" class="size-4">'
  + '<path d="M12 6.5C10 5 7 4.5 3.5 4.5v13c3.5 0 6.5.5 8.5 2 2-1.5 5-2 8.5-2v-13C17 4.5 14 5 12 6.5Zm0 0v13"/></svg>';

function link(above, words) {
  const line = above.cloneNode(true);
  const old = line.querySelector("a, button");
  const fresh = document.createElement("a");
  fresh.className = old.className;
  fresh.href = "/docs/";
  fresh.dataset.sveltekitReload = "";
  fresh.setAttribute("aria-label", "Docs");
  fresh.append(...old.childNodes);
  fresh.querySelector("svg").outerHTML = book;
  if (words) {
    fresh.lastElementChild?.querySelector("span")?.remove();
    const label = [...fresh.querySelectorAll("div")].findLast((node) => !node.children.length && node.textContent.trim());
    if (label) label.textContent = "Docs";
    [...fresh.children].slice(2).forEach((node) => node.remove());
  }
  old.replaceWith(fresh);
  line.dataset.aeion = "";
  above.after(line);
}

new MutationObserver(() => {
  const open = document.getElementById("sidebar-search-button")?.parentElement;
  const closed = document.getElementById("sidebar-open-button")?.closest('[role="presentation"]')?.querySelector('a[href="/"]')?.closest("div:has(> div.flex)");
  for (const above of [open, closed]) {
    if (above && !above.parentElement.querySelector("[data-aeion]")) link(above, above === open);
  }
}).observe(document.documentElement, { childList: true, subtree: true });
