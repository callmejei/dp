import React from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/nunito-sans/index.css";
import "@fontsource-variable/jetbrains-mono/index.css";
import "./shell/styles.css";
import App from "./shell/App";

createRoot(document.getElementById("root")).render(<App />);
