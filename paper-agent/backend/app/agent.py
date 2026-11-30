"""Agente de preguntas y respuestas sobre el artículo, construido con Pydantic AI.

Flujo por pregunta:
  1. (opcional) pre-recuperación: búsqueda híbrida con la pregunta del usuario → contexto inicial.
  2. El LLM responde; si necesita más evidencia llama la herramienta `search_paper`
     (o `paper_outline` para preguntas de estructura).
  3. Se devuelven respuesta, fuentes citadas, uso de tokens y tiempos.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import ModelMessage, ToolCallPart
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from .config import Settings
from .search import PaperSearch

INSTRUCTIONS = """\
Eres un asistente experto que responde preguntas EXCLUSIVAMENTE sobre un artículo científico tipo survey.

Reglas:
- Basa cada afirmación en los fragmentos del artículo que recibes (marcados [S1], [S2], ...).
  Cita las fuentes en línea con esas etiquetas, p. ej. "... según la taxonomía propuesta [S2]".
- Si el contexto no alcanza, usa la herramienta `search_paper` con una consulta concreta EN INGLÉS
  (el artículo está en inglés). Puedes llamarla varias veces con consultas distintas.
- Para preguntas sobre la estructura, secciones o de qué trata el artículo, usa `paper_outline`.
- Si después de buscar la información no está en el artículo, dilo claramente; no inventes datos,
  cifras ni referencias.
- Responde en el mismo idioma que la pregunta del usuario, de forma clara y concisa, usando
  Markdown (listas o tablas cuando ayuden).
"""

_THINK_RE = re.compile(r"<think>.*?</think>", re.S)


@dataclass
class AgentDeps:
    search: PaperSearch
    settings: Settings
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)  # chunk_id -> fuente
    retrieval_ms: float = 0.0
    searches: list[str] = field(default_factory=list)

    def register(self, hits: list[dict[str, Any]]) -> str:
        """Asigna etiquetas [S#] estables a los fragmentos y los formatea para el LLM."""
        blocks = []
        for h in hits:
            cid = h["chunk_id"]
            if cid not in self.sources:
                self.sources[cid] = {
                    "label": f"S{len(self.sources) + 1}",
                    "chunk_id": cid,
                    "section": h.get("section") or "—",
                    "pages": h.get("pages") or [],
                    "kind": h.get("kind", "text"),
                    "text": h.get("raw_text") or h.get("text", ""),
                    "score": h.get("rerank_score", h.get("score")),
                }
            src = self.sources[cid]
            pages = ", ".join(map(str, src["pages"])) or "?"
            blocks.append(
                f"[{src['label']}] (sección: {src['section']} · pág. {pages} · tipo: {src['kind']})\n{h['text']}"
            )
        return "\n\n---\n\n".join(blocks) if blocks else "Sin resultados."


agent = Agent(deps_type=AgentDeps, instructions=INSTRUCTIONS, retries=2)


@agent.tool
async def search_paper(ctx: RunContext[AgentDeps], query: str) -> str:
    """Busca en el artículo (búsqueda híbrida BM25 + semántica con reranking).

    Args:
        query: consulta concreta en inglés, p. ej. "evaluation metrics for retrieval".
    """
    t = time.perf_counter()
    hits, _ = await ctx.deps.search.search(query)
    ctx.deps.retrieval_ms += (time.perf_counter() - t) * 1000
    ctx.deps.searches.append(query)
    return ctx.deps.register(hits)


@agent.tool
async def paper_outline(ctx: RunContext[AgentDeps]) -> str:
    """Devuelve título y lista de secciones del artículo."""
    meta = await ctx.deps.search.get_meta()
    if not meta:
        return "No hay metadatos del artículo."
    secs = "\n".join(f"- {s}" for s in meta.get("sections", []))
    return f"Título: {meta.get('title')}\nPáginas: {meta.get('num_pages')}\nSecciones:\n{secs}"


# ---------------------------------------------------------------------------- modelos
def available_backends(s: Settings) -> dict[str, str]:
    b = {"ollama": s.ollama_model}
    if s.vllm_base_url:
        b["vllm"] = s.vllm_model
    return b


def build_model(backend: str, s: Settings) -> OpenAIChatModel:
    if backend == "vllm":
        if not s.vllm_base_url:
            raise ValueError("vLLM no está configurado (VLLM_BASE_URL vacío)")
        return OpenAIChatModel(
            s.vllm_model, provider=OpenAIProvider(base_url=s.vllm_base_url, api_key=s.vllm_api_key)
        )
    return OpenAIChatModel(s.ollama_model, provider=OllamaProvider(base_url=s.ollama_base_url))


async def answer_question(
    question: str,
    *,
    backend: str,
    search: PaperSearch,
    settings: Settings,
    history: list[ModelMessage] | None = None,
) -> dict[str, Any]:
    deps = AgentDeps(search=search, settings=settings)

    prompt = question
    if settings.pre_retrieve:
        t = time.perf_counter()
        hits, _ = await search.search(question)
        deps.retrieval_ms += (time.perf_counter() - t) * 1000
        context = deps.register(hits)
        prompt = (
            f"Fragmentos recuperados del artículo para esta pregunta:\n\n{context}\n\n"
            f"=====\nPregunta del usuario: {question}"
        )

    model = build_model(backend, settings)
    result = await agent.run(
        prompt,
        model=model,
        deps=deps,
        message_history=history or None,
        model_settings=ModelSettings(temperature=settings.llm_temperature, max_tokens=settings.llm_max_tokens),
    )

    usage = result.usage  # RunUsage (pydantic-ai 2.x: propiedad)
    new_msgs = result.new_messages()
    tool_calls = sum(
        1 for m in new_msgs for p in getattr(m, "parts", []) if isinstance(p, ToolCallPart)
    )
    answer = _THINK_RE.sub("", str(result.output)).strip()

    # Sólo mostramos las fuentes que el modelo citó; si no citó ninguna, mostramos todas.
    cited = set(re.findall(r"\[(S\d+)\]", answer))
    sources = [s for s in deps.sources.values() if not cited or s["label"] in cited]

    return {
        "answer": answer,
        "sources": sources,
        "model": model.model_name,
        "input_tokens": getattr(usage, "input_tokens", 0) or 0,
        "output_tokens": getattr(usage, "output_tokens", 0) or 0,
        "requests": getattr(usage, "requests", 0) or 0,
        "tool_calls": tool_calls,
        "retrieval_ms": int(deps.retrieval_ms),
        "searches": deps.searches,
        "all_messages": result.all_messages(),
    }
