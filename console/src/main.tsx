import "@fontsource-variable/onest";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";
import { isDesktop } from "./desktop";

// In the desktop window the browser's own menu (Back, Reload, Inspect…) has no place; text fields keep theirs for copy and paste.
if (isDesktop()) {
  document.addEventListener("contextmenu", (e) => {
    const el = e.target as HTMLElement | null;
    if (!el?.closest("input, textarea, .selectable")) e.preventDefault();
  });
}

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
