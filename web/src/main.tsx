import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "@fontsource/ibm-plex-sans/latin-700.css";
import "@fontsource/jetbrains-mono/latin-400.css";
import "@fontsource/jetbrains-mono/latin-500.css";
import "@fontsource/jetbrains-mono/latin-700.css";
import "./styles.css";
import App from "./App";
import { CopilotPad } from "./components/CopilotPad";

// A co-pilot link opens only the second authorizer's pad, never the whole console.
const copilot = new URLSearchParams(location.hash.slice(1)).get("copilot") || new URLSearchParams(location.search).get("copilot");

createRoot(document.getElementById("root")!).render(<StrictMode>{copilot ? <CopilotPad token={copilot} /> : <App />}</StrictMode>);
