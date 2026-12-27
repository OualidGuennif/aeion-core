// Added to BookStack, before the page is drawn: light or dark as in the chat, and the diagrams.
"use strict";
const root = document.documentElement;
const system = matchMedia("(prefers-color-scheme: dark)");
const chosen = () => { try { return localStorage.getItem("theme") ?? "system"; } catch { return "system"; } }; // The chat keeps it there.
const isDark = () => /dark/.test(chosen()) || chosen() === "system" && system.matches;
const frames = new Map();
const send = (frame) => frame.contentWindow?.postMessage({ source: frames.get(frame).textContent, dark: isDark() }, "*");

function paint() {
  root.classList.toggle("dark-mode", isDark());
  root.style.colorScheme = isDark() ? "dark" : "light";
  for (const frame of frames.keys()) send(frame);
}
paint();
system.addEventListener("change", paint);
addEventListener("storage", paint);
addEventListener("click", (event) => {
  if (!event.target.closest?.("[data-theme-button]")) return;
  try { localStorage.setItem("theme", isDark() ? "light" : "dark"); } catch { /* No storage: the system decides. */ }
  paint();
});

// A diagram is a text in a page. A frame that can load nothing and reach nothing takes its place and draws it. The text comes back
// when it cannot be drawn.
function draw(code) {
  const block = code.closest("pre");
  if (!block?.isConnected || block.dataset.text) return;  // Drawn already, for it is seen inside each element that holds it, or never.
  const frame = document.createElement("iframe");
  frame.className = "aeion-diagram";
  frame.title = "Diagram";
  frame.setAttribute("sandbox", "allow-scripts");
  frame.src = "/library/static/diagram.html";
  frames.set(frame, block);
  block.replaceWith(frame);
}
addEventListener("message", ({ source, data }) => {
  const frame = [...frames.keys()].find((one) => one.contentWindow === source);
  if (!frame) return;
  if (data === "ready") send(frame);
  if (Number.isFinite(data?.height)) frame.style.height = `${Math.min(data.height, 20000)}px`;
  if (data?.error) {
    frames.get(frame).dataset.text = "yes";
    frame.replaceWith(frames.get(frame));
    frames.delete(frame);
  }
});
// Before BookStack's own script, which makes an editor of each block of code.
new MutationObserver((changes) => {
  for (const { addedNodes } of changes) for (const node of addedNodes) {
    if (node.nodeType === 1) for (const code of node.matches("code.language-mermaid") ? [node] : node.querySelectorAll("code.language-mermaid")) draw(code);
  }
}).observe(root, { childList: true, subtree: true });
