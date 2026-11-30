import { Fragment, useCallback, useEffect, useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, fmtMs, fmtNum } from "../api";
import { Sources } from "../components/Answer";

const PAGE = 20;
const C1 = "#2f5bd3";
const C2 = "#e0803a";

function Login({ onOk, error }) {
  const [t, setT] = useState("");
  return (
    <form className="login" onSubmit={(e) => { e.preventDefault(); localStorage.setItem("adminToken", t); onOk(); }}>
      <h2>Panel de administración</h2>
      <p className="muted">Ingresa el <code>ADMIN_TOKEN</code> definido en el archivo <code>.env</code>.</p>
      {error && <div className="error">{error}</div>}
      <input type="password" value={t} onChange={(e) => setT(e.target.value.trim())} placeholder="Token" autoFocus />
      <button className="primary">Entrar</button>
    </form>
  );
}

function Kpi({ label, value, sub }) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  );
}

const pct = (x) => `${((x || 0) * 100).toFixed(0)}%`;
const fmtT = (iso, bucket) => {
  const d = new Date(iso);
  return bucket === "hour"
    ? d.toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString("es-MX", { day: "2-digit", month: "short" });
};

export default function AdminPage() {
  const [authed, setAuthed] = useState(!!localStorage.getItem("adminToken"));
  const [days, setDays] = useState(7);
  const [stats, setStats] = useState(null);
  const [rows, setRows] = useState({ items: [], total: 0 });
  const [offset, setOffset] = useState(0);
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(null);
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    try {
      setErr("");
      const [s, r] = await Promise.all([api.stats(days), api.interactions(PAGE, offset, search)]);
      setStats(s); setRows(r);
    } catch (e) {
      if (e.status === 401) {
        localStorage.removeItem("adminToken");
        setAuthed(false);
        setErr("Token incorrecto: no coincide con ADMIN_TOKEN de la API (revisa con: docker compose exec api printenv ADMIN_TOKEN).");
        return;
      }
      setErr(e.message);
    }
  }, [days, offset, search]);

  useEffect(() => { if (authed) load(); }, [authed, load]);
  useEffect(() => {
    if (!authed) return undefined;
    const t = setInterval(load, 15000); // auto-refresh
    return () => clearInterval(t);
  }, [authed, load]);

  if (!authed) return <Login error={err} onOk={() => { setErr(""); setAuthed(true); }} />;
  const t = stats?.totals;
  const series = (stats?.series || []).map((p) => ({ ...p, label: fmtT(p.t, stats.bucket) }));

  return (
    <div className="page admin">
      <div className="toolbar">
        <h2>Estadísticas de conversaciones</h2>
        <div className="row">
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={1}>Últimas 24 h</option>
            <option value={7}>Últimos 7 días</option>
            <option value={30}>Últimos 30 días</option>
            <option value={365}>Último año</option>
          </select>
          <button className="ghost" onClick={load}>↻ Actualizar</button>
          <button className="ghost" onClick={() => api.clearCache().then(load)}>Vaciar caché</button>
          <button className="ghost" onClick={() => { localStorage.removeItem("adminToken"); setAuthed(false); }}>Salir</button>
        </div>
      </div>
      {err && <div className="error">{err}</div>}

      {t && (
        <>
          <section className="kpis">
            <Kpi label="Interacciones" value={fmtNum(t.interactions)} sub={`${fmtNum(t.conversations)} conversaciones`} />
            <Kpi label="Tiempo promedio" value={fmtMs(t.avg_latency_ms)} sub={`p50 ${fmtMs(t.p50_latency_ms)} · p95 ${fmtMs(t.p95_latency_ms)}`} />
            <Kpi label="Recuperación / LLM" value={fmtMs(t.avg_retrieval_ms)} sub={`LLM ${fmtMs(t.avg_llm_ms)} prom.`} />
            <Kpi label="Tokens de entrada" value={fmtNum(t.total_input_tokens)} sub={`${fmtNum(t.avg_input_tokens)} prom. por respuesta`} />
            <Kpi label="Tokens de salida" value={fmtNum(t.total_output_tokens)} sub={`${fmtNum(t.avg_output_tokens)} prom. por respuesta`} />
            <Kpi label="Aciertos de caché" value={pct(t.cache_hit_rate)} sub={`errores ${pct(t.error_rate)}`} />
            <Kpi label="Herramientas" value={(t.avg_tool_calls || 0).toFixed(2)} sub="llamadas prom. a search_paper" />
            <Kpi label="Feedback" value={`👍 ${t.feedback_up} · 👎 ${t.feedback_down}`} />
          </section>

          <section className="charts">
            <div className="card">
              <h3>Interacciones y latencia promedio</h3>
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={series}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
                  <XAxis dataKey="label" fontSize={12} />
                  <YAxis yAxisId="l" fontSize={12} allowDecimals={false} />
                  <YAxis yAxisId="r" orientation="right" fontSize={12} unit=" ms" />
                  <Tooltip />
                  <Legend />
                  <Line yAxisId="l" dataKey="n" name="Interacciones" stroke={C1} strokeWidth={2} dot={false} />
                  <Line yAxisId="r" dataKey="avg_latency_ms" name="Latencia (ms)" stroke={C2} strokeWidth={2} dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
            <div className="card">
              <h3>Tokens de entrada vs. salida</h3>
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={series}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
                  <XAxis dataKey="label" fontSize={12} />
                  <YAxis fontSize={12} />
                  <Tooltip />
                  <Legend />
                  <Bar dataKey="input_tokens" name="Entrada" fill={C1} />
                  <Bar dataKey="output_tokens" name="Salida" fill={C2} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="two-col">
            <div className="card">
              <h3>Por modelo</h3>
              <table>
                <thead><tr><th>Backend</th><th>Modelo</th><th>N</th><th>Latencia</th><th>Tok in</th><th>Tok out</th><th>tok/s</th></tr></thead>
                <tbody>
                  {stats.by_model.map((m) => (
                    <tr key={m.backend + m.model}>
                      <td>{m.backend}</td><td className="mono">{m.model}</td><td>{m.n}</td>
                      <td>{fmtMs(m.avg_latency_ms)}</td><td>{fmtNum(m.avg_input_tokens)}</td>
                      <td>{fmtNum(m.avg_output_tokens)}</td><td>{(m.tokens_per_s || 0).toFixed(1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="muted small">
                Modos: {stats.by_mode.map((m) => `${m.mode === "chat" ? "conversación" : "pregunta única"} ${m.n}`).join(" · ") || "—"}
              </p>
            </div>
            <div className="card">
              <h3>Secciones más consultadas</h3>
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={stats.top_sections} layout="vertical" margin={{ left: 20 }}>
                  <XAxis type="number" fontSize={12} allowDecimals={false} />
                  <YAxis type="category" dataKey="section" width={170} fontSize={11} />
                  <Tooltip />
                  <Bar dataKey="n" name="Veces citada" fill={C1} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>
        </>
      )}

      <section className="card">
        <div className="toolbar">
          <h3>Historial de preguntas y respuestas ({fmtNum(rows.total)})</h3>
          <form className="row" onSubmit={(e) => { e.preventDefault(); setOffset(0); setSearch(q); }}>
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Buscar texto…" />
            <button className="ghost">Buscar</button>
          </form>
        </div>
        <table className="log">
          <thead>
            <tr><th>Fecha</th><th>Modo</th><th>Modelo</th><th>Pregunta</th><th>In</th><th>Out</th><th>Tiempo</th><th></th></tr>
          </thead>
          <tbody>
            {rows.items.map((r) => (
              <Fragment key={r.id}>
                <tr className={`clickable ${r.error ? "err" : ""}`} onClick={() => setOpen(open === r.id ? null : r.id)}>
                  <td className="nowrap">{new Date(r.created_at).toLocaleString("es-MX")}</td>
                  <td>{r.mode === "chat" ? "chat" : "única"}</td>
                  <td className="mono small">{r.model}</td>
                  <td className="q">{r.question}</td>
                  <td>{r.cache_hit ? "—" : fmtNum(r.input_tokens)}</td>
                  <td>{r.cache_hit ? "—" : fmtNum(r.output_tokens)}</td>
                  <td className="nowrap">{fmtMs(r.latency_ms)}</td>
                  <td>{r.cache_hit ? <span className="pill">caché</span> : r.error ? <span className="pill red">error</span> : r.feedback === 1 ? "👍" : r.feedback === -1 ? "👎" : ""}</td>
                </tr>
                {open === r.id && (
                  <tr className="detail">
                    <td colSpan={8}>
                      <div className="detail-grid">
                        <div>
                          <h4>Pregunta</h4><p>{r.question}</p>
                          <h4>Respuesta del modelo</h4>
                          {r.error ? <pre className="error">{r.error}</pre> : (
                            <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]}>{r.answer || ""}</ReactMarkdown></div>
                          )}
                        </div>
                        <div>
                          <h4>Métricas</h4>
                          <ul className="metrics">
                            <li>Recuperación: {fmtMs(r.retrieval_ms)}</li>
                            <li>LLM: {fmtMs(r.llm_ms)}</li>
                            <li>Peticiones al LLM: {r.requests}</li>
                            <li>Llamadas a herramientas: {r.tool_calls}</li>
                            <li>Conversación: <span className="mono small">{r.conversation_id?.slice(0, 8) || "—"}</span></li>
                          </ul>
                          <h4>Fuentes</h4>
                          <Sources sources={r.sources} />
                        </div>
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        <div className="pager">
          <button className="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Anterior</button>
          <span className="muted">{rows.total ? `${offset + 1}–${Math.min(offset + PAGE, rows.total)} de ${rows.total}` : "Sin datos"}</span>
          <button className="ghost" disabled={offset + PAGE >= rows.total} onClick={() => setOffset(offset + PAGE)}>Siguiente →</button>
        </div>
      </section>
    </div>
  );
}
