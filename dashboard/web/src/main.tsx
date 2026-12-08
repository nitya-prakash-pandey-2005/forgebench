import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/geist";
import "@fontsource-variable/jetbrains-mono";
import "@fontsource-variable/sora";
import "@fontsource/barlow-condensed/500.css";
import "@fontsource/barlow-condensed/600.css";
import "@fontsource/barlow-condensed/700.css";
import "./index.css";
import { App } from "./App";

// After a redeploy, an open tab may ask for chunk files that no longer exist: reload once to get the new build.
window.addEventListener("vite:preloadError", (e) => {
  const key = "fb.chunkReload";
  const last = Number(sessionStorage.getItem(key) || "0");
  if (Date.now() - last < 30_000) return;
  sessionStorage.setItem(key, String(Date.now()));
  e.preventDefault();
  window.location.reload();
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
