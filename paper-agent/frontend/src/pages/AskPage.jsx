import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import Answer from "../components/Answer";

const EXAMPLES = [
  "¿Cuál es el objetivo principal de este survey?",
  "¿Qué taxonomía propone el artículo?",
  "¿Qué métricas de evaluación se discuten?",
  "¿Cuáles son los retos abiertos y trabajo futuro?",
];

function Thinking() {
  return (
    <div className="thinking">
      <span /><span /><span /> Buscando en el artículo y redactando…
    </div>
  );
}

function SingleQuestion({ backend }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");

  const submit = async (question = q) => {
    if (!question.trim() || loading) return;
    setQ(question);
    setLoading(true); setErr(""); setRes(null);
    try { setRes(await api.ask(question, backend)); }
    catch (e) { setErr(e.message); }
    finally { setLoading(false); }
  };

  return (
    <div className="single">
      <form className="askbox" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <textarea
          value={q} rows={3} placeholder="Escribe una pregunta sobre el artículo…"
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }}
        />
        <button className="primary" disabled={loading || !q.trim()}>Preguntar</button>
      </form>
      {!res && !loading && (
        <div className="examples">
          {EXAMPLES.map((ex) => <button key={ex} onClick={() => submit(ex)}>{ex}</button>)}
        </div>
      )}
      {loading && <Thinking />}
      {err && <div className="error">{err}</div>}
      {res && <Answer data={res} />}
    </div>
  );
}

function Chat({ backend }) {
  const [cid, setCid] = useState(() => localStorage.getItem("conversationId"));
  const [msgs, setMsgs] = useState([]);
  const [q, setQ] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const endRef = useRef(null);

  useEffect(() => {
    if (cid) api.getChat(cid).then((d) => setMsgs(d.messages)).catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [msgs, loading]);

  const send = async (question = q) => {
    if (!question.trim() || loading) return;
    setQ(""); setErr("");
    setMsgs((m) => [...m, { role: "user", content: question }]);
    setLoading(true);
    try {
      const r = await api.chat(question, cid, backend);
      setCid(r.conversation_id);
      localStorage.setItem("conversationId", r.conversation_id);
      setMsgs((m) => [...m, { role: "assistant", content: r.answer, sources: r.sources, stats: r.stats, id: r.id }]);
    } catch (e) { setErr(e.message); }
    finally { setLoading(false); }
  };

  const reset = async () => {
    if (cid) await api.deleteChat(cid).catch(() => {});
    localStorage.removeItem("conversationId");
    setCid(null); setMsgs([]);
  };

  return (
    <div className="chat">
      <div className="chat-log">
        {msgs.length === 0 && (
          <div className="empty">
            <p>Conversa con el artículo. El agente recuerda el contexto de la conversación.</p>
            <div className="examples">
              {EXAMPLES.map((ex) => <button key={ex} onClick={() => send(ex)}>{ex}</button>)}
            </div>
          </div>
        )}
        {msgs.map((m, i) =>
          m.role === "user" ? (
            <div key={i} className="bubble user">{m.content}</div>
          ) : (
            <div key={i} className="bubble bot">
              <Answer data={{ answer: m.content, sources: m.sources, stats: m.stats, id: m.id }} />
            </div>
          )
        )}
        {loading && <div className="bubble bot"><Thinking /></div>}
        {err && <div className="error">{err}</div>}
        <div ref={endRef} />
      </div>
      <form className="chat-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <button type="button" className="ghost" onClick={reset} title="Nueva conversación">＋ Nueva</button>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Pregunta algo…" />
        <button className="primary" disabled={loading || !q.trim()}>Enviar</button>
      </form>
    </div>
  );
}

export default function AskPage({ health }) {
  const [mode, setMode] = useState(() => localStorage.getItem("mode") || "chat");
  const backends = health?.backends || { ollama: "Ollama" };
  const [backend, setBackend] = useState(null);
  const current = backend || health?.default_backend || "ollama";

  const changeMode = (m) => { setMode(m); localStorage.setItem("mode", m); };

  return (
    <div className="page">
      <div className="toolbar">
        <div className="segmented">
          <button className={mode === "chat" ? "on" : ""} onClick={() => changeMode("chat")}>Conversación</button>
          <button className={mode === "single" ? "on" : ""} onClick={() => changeMode("single")}>Pregunta única</button>
        </div>
        <label className="model-picker">
          Modelo
          <select value={current} onChange={(e) => setBackend(e.target.value)}>
            {Object.entries(backends).map(([k, v]) => (
              <option key={k} value={k}>{k} · {v}</option>
            ))}
          </select>
        </label>
      </div>
      {health && !health.chunks_indexed && (
        <div className="warn">Todavía no hay fragmentos indexados. Corre la ingesta (ver README).</div>
      )}
      {mode === "chat" ? <Chat backend={current} /> : <SingleQuestion backend={current} />}
    </div>
  );
}
