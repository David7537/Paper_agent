"""API FastAPI: /api/ask (pregunta única), /api/chat (conversación), /api/admin/* (estadísticas)."""
import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .agent import answer_question, available_backends
from .cache import Cache
from .config import get_settings
from .db import Database
from .models_client import ModelsClient
from .search import PaperSearch

log = logging.getLogger("paper-agent")
logging.basicConfig(level=logging.INFO)
settings = get_settings()


class State:
    db: Database
    cache: Cache
    models: ModelsClient
    search: PaperSearch


state = State()


@asynccontextmanager
async def lifespan(app: FastAPI):
    state.db = Database(settings.postgres_dsn)
    state.cache = Cache(settings.redis_url)
    state.models = ModelsClient(settings.models_url)
    state.search = PaperSearch(settings, state.models, state.cache)
    for attempt in range(30):  # espera a que Postgres / OpenSearch terminen de arrancar
        try:
            await state.db.connect()
            await state.search.ensure_pipeline()
            break
        except Exception as e:  # noqa: BLE001
            log.warning("Esperando dependencias (%s): %s", attempt, e)
            await asyncio.sleep(2)
    yield
    await state.db.close()
    await state.cache.close()
    await state.models.close()
    await state.search.close()


app = FastAPI(title="Paper Agent", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ----------------------------------------------------------------------------- esquemas
class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    backend: Literal["ollama", "vllm"] | None = None


class ChatRequest(AskRequest):
    conversation_id: str | None = None


class FeedbackRequest(BaseModel):
    value: Literal[1, -1]


def client_ip(request: Request) -> str:
    # ngrok y nginx mandan la IP real en X-Forwarded-For
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


async def rate_limit(request: Request) -> str:
    ip = client_ip(request)
    if not await state.cache.allow(ip, settings.rate_limit_per_minute):
        raise HTTPException(429, "Demasiadas peticiones, espera un minuto.")
    return ip


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    if x_admin_token != settings.admin_token:
        raise HTTPException(401, "Token de administrador inválido")


def pick_backend(requested: str | None) -> str:
    backend = requested or settings.default_backend
    if backend not in available_backends(settings):
        raise HTTPException(400, f"Backend '{backend}' no disponible")
    return backend


# ----------------------------------------------------------------------------- núcleo
async def run_and_log(question: str, backend: str, mode: str, ip: str,
                      conversation_id: str | None = None, history=None) -> tuple[dict, list | None]:
    t0 = time.perf_counter()
    row = {"mode": mode, "backend": backend, "question": question,
           "conversation_id": conversation_id, "client_ip": ip,
           "model": available_backends(settings)[backend]}
    try:
        out = await answer_question(question, backend=backend, search=state.search,
                                    settings=settings, history=history)
    except Exception as e:  # noqa: BLE001
        latency = int((time.perf_counter() - t0) * 1000)
        log.exception("Error en el agente")
        await state.db.log_interaction({**row, "error": str(e)[:2000], "latency_ms": latency})
        raise HTTPException(502, f"El modelo falló: {e}") from e

    latency = int((time.perf_counter() - t0) * 1000)
    messages = out.pop("all_messages")
    row.update({k: out[k] for k in ("answer", "sources", "model", "input_tokens", "output_tokens",
                                    "requests", "tool_calls", "retrieval_ms")})
    row["latency_ms"] = latency
    row["llm_ms"] = max(latency - out["retrieval_ms"], 0)
    interaction_id = await state.db.log_interaction(row)
    resp = {
        "id": interaction_id,
        "answer": out["answer"],
        "sources": out["sources"],
        "searches": out["searches"],
        "stats": {
            "model": out["model"], "backend": backend, "latency_ms": latency,
            "retrieval_ms": out["retrieval_ms"], "input_tokens": out["input_tokens"],
            "output_tokens": out["output_tokens"], "tool_calls": out["tool_calls"],
            "cache_hit": False,
        },
    }
    return resp, messages


# ----------------------------------------------------------------------------- rutas públicas
@app.get("/api/health")
async def health():
    info = {"api": "ok", "backends": available_backends(settings),
            "default_backend": settings.default_backend}
    try:
        info["redis"] = await state.cache.ping()
        info["chunks_indexed"] = await state.search.count()
        meta = await state.search.get_meta()
        info["paper"] = {"title": meta.get("title"), "num_pages": meta.get("num_pages"),
                         "source": meta.get("source")} if meta else None
        info["models"] = await state.models.health()
    except Exception as e:  # noqa: BLE001
        info["warning"] = str(e)
    return info


@app.post("/api/ask")
async def ask(req: AskRequest, ip: str = Depends(rate_limit)):
    """Modo 'caja de una pregunta': sin historial, con caché en Redis."""
    backend = pick_backend(req.backend)
    t0 = time.perf_counter()
    cached = await state.cache.get_answer(req.question, backend)
    if cached:
        latency = int((time.perf_counter() - t0) * 1000)
        iid = await state.db.log_interaction({
            "mode": "single", "backend": backend, "model": cached["stats"]["model"],
            "question": req.question, "answer": cached["answer"], "sources": cached["sources"],
            "latency_ms": latency, "cache_hit": True, "client_ip": ip,
        })
        return {**cached, "id": iid, "stats": {**cached["stats"], "latency_ms": latency,
                                                "cache_hit": True, "input_tokens": 0,
                                                "output_tokens": 0}}
    resp, _ = await run_and_log(req.question, backend, "single", ip)
    await state.cache.set_answer(req.question, backend, resp, settings.cache_ttl_seconds)
    return resp


@app.post("/api/chat")
async def chat(req: ChatRequest, ip: str = Depends(rate_limit)):
    """Modo conversación: el historial de mensajes de Pydantic AI vive en Redis."""
    backend = pick_backend(req.backend)
    cid = req.conversation_id or str(uuid.uuid4())
    history = await state.cache.get_history(cid)
    resp, messages = await run_and_log(req.question, backend, "chat", ip, cid, history)
    await state.cache.save_history(cid, messages, settings.history_ttl_seconds,
                                   settings.history_max_messages)
    await state.cache.append_transcript(cid, {"role": "user", "content": req.question},
                                        settings.history_ttl_seconds)
    await state.cache.append_transcript(cid, {"role": "assistant", "content": resp["answer"],
                                              "sources": resp["sources"], "stats": resp["stats"],
                                              "id": resp["id"]}, settings.history_ttl_seconds)
    return {**resp, "conversation_id": cid}


@app.get("/api/chat/{conversation_id}")
async def get_chat(conversation_id: str):
    return {"conversation_id": conversation_id,
            "messages": await state.cache.get_transcript(conversation_id)}


@app.delete("/api/chat/{conversation_id}")
async def delete_chat(conversation_id: str):
    await state.cache.delete_conversation(conversation_id)
    return {"ok": True}


@app.post("/api/feedback/{interaction_id}")
async def feedback(interaction_id: str, req: FeedbackRequest):
    if not await state.db.set_feedback(interaction_id, req.value):
        raise HTTPException(404, "Interacción no encontrada")
    return {"ok": True}


# ----------------------------------------------------------------------------- admin
@app.get("/api/admin/stats", dependencies=[Depends(require_admin)])
async def admin_stats(days: int = Query(7, ge=1, le=365)):
    return await state.db.stats(days)


@app.get("/api/admin/interactions", dependencies=[Depends(require_admin)])
async def admin_interactions(limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0),
                             q: str | None = None):
    return await state.db.list_interactions(limit, offset, q)


@app.post("/api/admin/cache/clear", dependencies=[Depends(require_admin)])
async def admin_clear_cache():
    return {"deleted": await state.cache.clear_answers()}
