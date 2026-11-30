import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, fmtMs, fmtNum } from "../api";

export function Sources({ sources }) {
  const [open, setOpen] = useState(null);
  if (!sources?.length) return null;
  return (
    <div className="sources">
      {sources.map((s) => (
        <div key={s.chunk_id} className={`source ${open === s.chunk_id ? "open" : ""}`}>
          <button className="source-head" onClick={() => setOpen(open === s.chunk_id ? null : s.chunk_id)}>
            <span className="tag">{s.label}</span>
            <span className="source-section">{s.section}</span>
            <span className="muted">
              {s.kind !== "text" && <em>{s.kind} · </em>}pág. {s.pages?.join(", ") || "?"}
            </span>
          </button>
          {open === s.chunk_id && <pre className="source-text">{s.text}</pre>}
        </div>
      ))}
    </div>
  );
}

export function StatsLine({ stats }) {
  if (!stats) return null;
  return (
    <div className="statsline">
      <span>{stats.model}</span>
      <span>⏱ {fmtMs(stats.latency_ms)}</span>
      {stats.cache_hit ? (
        <span className="pill">caché Redis</span>
      ) : (
        <>
          <span>↓ {fmtNum(stats.input_tokens)} in</span>
          <span>↑ {fmtNum(stats.output_tokens)} out</span>
          <span>🔎 {fmtMs(stats.retrieval_ms)}</span>
          {stats.tool_calls > 0 && <span>🛠 {stats.tool_calls}</span>}
        </>
      )}
    </div>
  );
}

export function Feedback({ id }) {
  const [sent, setSent] = useState(null);
  if (!id) return null;
  const send = (v) => api.feedback(id, v).then(() => setSent(v)).catch(() => {});
  return (
    <span className="feedback">
      <button className={sent === 1 ? "on" : ""} onClick={() => send(1)} title="Útil">👍</button>
      <button className={sent === -1 ? "on" : ""} onClick={() => send(-1)} title="No útil">👎</button>
    </span>
  );
}

export default function Answer({ data }) {
  return (
    <div className="answer">
      <div className="markdown">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{data.answer}</ReactMarkdown>
      </div>
      <Sources sources={data.sources} />
      <div className="answer-foot">
        <StatsLine stats={data.stats} />
        <Feedback id={data.id} />
      </div>
    </div>
  );
}
