// Inside the frame of one diagram: it receives a text, draws it, and says how tall it is.
"use strict";
const box = document.getElementById("drawing");
const tell = () => parent.postMessage({ height: Math.ceil(box.getBoundingClientRect().height) }, "*");
let turn = 0;

addEventListener("message", async (event) => {
  if (event.source !== parent) return;
  const { source, dark } = event.data;
  const ink = dark ? "#f1f5f3" : "#16201c";
  const line = dark ? "#6c7b75" : "#7d8c86";
  const surface = dark ? "#1e2623" : "#e6ebea";
  box.style.scrollbarColor = `${line} transparent`;  // A colour scheme of its own would give the frame a background.
  mermaid.initialize({
    startOnLoad: false, securityLevel: "strict", theme: "base", fontFamily: "Barlow, system-ui, sans-serif",
    themeVariables: {
      dropShadow: "none", useGradient: false, darkMode: dark, background: dark ? "#222222" : "#ffffff", primaryColor: surface, primaryTextColor: ink, primaryBorderColor: line,
      lineColor: line, textColor: ink, secondaryColor: surface, tertiaryColor: "transparent", edgeLabelBackground: dark ? "#222222" : "#ffffff",
    },
  });
  try {
    const { svg } = await mermaid.render(`diagram-${++turn}`, source);
    box.innerHTML = svg;
    // A wide one stays legible: below seven tenths of its size it scrolls.
    const drawn = box.querySelector("svg");
    drawn.style.minWidth = `${Math.round(drawn.viewBox.baseVal.width * 0.7)}px`;
    tell();
  } catch (error) {
    parent.postMessage({ error: String(error?.message ?? error).slice(0, 300) }, "*");
  }
});
new ResizeObserver(tell).observe(box);
parent.postMessage("ready", "*");
