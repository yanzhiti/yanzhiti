import { createRoot } from "react-dom/client";

import { PetApp } from "./pet-app";
import "./pet.css";

const rootEl = document.getElementById("root");
if (!rootEl) throw new Error("pet: #root missing");

createRoot(rootEl).render(<PetApp />);
