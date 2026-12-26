import { createRoot } from "react-dom/client";

import { IslandApp } from "./island-app";
import "./island.css";

const rootEl = document.getElementById("root");
if (!rootEl) throw new Error("island: #root missing");

createRoot(rootEl).render(<IslandApp />);
