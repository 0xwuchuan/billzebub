import geistUrl from "@fontsource-variable/geist/files/geist-latin-wght-normal.woff2?url";
import { Agentation } from "agentation";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/shell.css";
import "./styles/screens.css";

localStorage.removeItem("bz.theme");
const fontPreload = document.createElement("link");
fontPreload.rel = "preload";
fontPreload.as = "font";
fontPreload.type = "font/woff2";
fontPreload.crossOrigin = "anonymous";
fontPreload.href = geistUrl;
document.head.append(fontPreload);

const root = document.getElementById("root");

if (root === null) {
  throw new Error("Billzebub root element is missing");
}

createRoot(root).render(
  <StrictMode>
    <App />
    {import.meta.env.DEV ? (
      <Agentation endpoint="http://localhost:4747" />
    ) : null}
  </StrictMode>,
);
