import geistUrl from "@fontsource-variable/geist/files/geist-latin-wght-normal.woff2?url";
import geistMonoUrl from "@fontsource-variable/geist-mono/files/geist-mono-latin-wght-normal.woff2?url";
import { Agentation } from "agentation";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import { SignInPage } from "./pages/SignInPage";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/shell.css";
import "./styles/screens.css";
import "./styles/accounts.css";
import "./styles/auth.css";

try {
  localStorage.removeItem("bz.theme");
} catch {
  // Storage can be blocked (private mode); the stale key is harmless then.
}
for (const href of [geistUrl, geistMonoUrl]) {
  const fontPreload = document.createElement("link");
  fontPreload.rel = "preload";
  fontPreload.as = "font";
  fontPreload.type = "font/woff2";
  fontPreload.crossOrigin = "anonymous";
  fontPreload.href = href;
  document.head.append(fontPreload);
}

const root = document.getElementById("root");

if (root === null) {
  throw new Error("Billzebub root element is missing");
}

createRoot(root).render(
  <StrictMode>
    {window.location.pathname === "/signin" ? <SignInPage /> : <App />}
    {import.meta.env.DEV ? (
      <Agentation endpoint="http://localhost:4747" />
    ) : null}
  </StrictMode>,
);
