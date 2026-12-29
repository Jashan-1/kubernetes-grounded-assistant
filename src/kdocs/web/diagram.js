"use strict";
// Runs in a sandboxed frame that cannot reach the console, its storage or the network. It gets text and sends back a height.
addEventListener("message", async (e) => {
  if (e.source !== parent) return;
  try {
    mermaid.initialize({ startOnLoad: false, securityLevel: "strict", suppressErrorRendering: true });
    const { svg } = await mermaid.render("diagram", e.data);
    document.body.innerHTML = svg; // Mermaid's own output, cleaned by its strict mode
    new ResizeObserver(() => parent.postMessage({ height: document.body.offsetHeight }, "*")).observe(document.body);
  } catch (error) {
    parent.postMessage({ failed: String(error) }, "*");
  }
});
parent.postMessage({ ready: true }, "*");
