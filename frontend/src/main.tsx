import React from "react";
import { createRoot } from "react-dom/client";
import "maplibre-gl/dist/maplibre-gl.css";
import "./atlas.css";
import { App } from "./App";

if (location.pathname === "/" || location.pathname === "") {
  history.replaceState(history.state, "", `/provenance${location.search}${location.hash}`);
}

const root = createRoot(document.getElementById("root")!);
root.render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
