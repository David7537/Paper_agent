async function request(path, { method = "GET", body, admin = false } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (admin) headers["x-admin-token"] = localStorage.getItem("adminToken") || "";
  const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export const api = {
  health: () => request("/api/health"),
  ask: (question, backend) => request("/api/ask", { method: "POST", body: { question, backend } }),
  chat: (question, conversation_id, backend) =>
    request("/api/chat", { method: "POST", body: { question, conversation_id, backend } }),
  getChat: (id) => request(`/api/chat/${id}`),
  deleteChat: (id) => request(`/api/chat/${id}`, { method: "DELETE" }),
  feedback: (id, value) => request(`/api/feedback/${id}`, { method: "POST", body: { value } }),
  stats: (days) => request(`/api/admin/stats?days=${days}`, { admin: true }),
  interactions: (limit, offset, q) =>
    request(`/api/admin/interactions?limit=${limit}&offset=${offset}${q ? `&q=${encodeURIComponent(q)}` : ""}`, {
      admin: true,
    }),
  clearCache: () => request("/api/admin/cache/clear", { method: "POST", admin: true }),
};

export const fmtMs = (ms) => (ms == null ? "—" : ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`);
export const fmtNum = (n) => (n == null ? "—" : Number(n).toLocaleString("es-MX"));
