import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { api } from "./api";
import AskPage from "./pages/AskPage";
import AdminPage from "./pages/AdminPage";
import "./styles.css";

function Layout() {
  const [health, setHealth] = useState(null);
  useEffect(() => {
    api.health().then(setHealth).catch(() => setHealth({ api: "error" }));
  }, []);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">◆</span>
          <div>
            <div className="brand-title">Paper Agent</div>
            <div className="brand-sub" title={health?.paper?.title}>
              {health?.paper?.title || (health ? "Sin artículo indexado" : "Conectando…")}
            </div>
          </div>
        </div>
        <nav>
          <NavLink to="/" end>Preguntar</NavLink>
          <NavLink to="/admin">Admin</NavLink>
        </nav>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<AskPage health={health} />} />
          <Route path="/admin" element={<AdminPage />} />
        </Routes>
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")).render(
  <BrowserRouter>
    <Layout />
  </BrowserRouter>
);
