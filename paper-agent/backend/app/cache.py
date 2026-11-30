"""Redis: historial de conversaciones, caché de respuestas, caché de embeddings y rate limit."""
import hashlib
import json
import re
from typing import Any

import redis.asyncio as aioredis
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


class Cache:
    def __init__(self, url: str):
        self.r = aioredis.from_url(url, decode_responses=False)

    async def close(self) -> None:
        await self.r.aclose()

    async def ping(self) -> bool:
        return bool(await self.r.ping())

    # ---------- historial de chat (mensajes de Pydantic AI serializados) ----------
    async def get_history(self, conversation_id: str) -> list[ModelMessage]:
        raw = await self.r.get(f"conv:{conversation_id}:messages")
        if not raw:
            return []
        return ModelMessagesTypeAdapter.validate_json(raw)

    async def save_history(self, conversation_id: str, messages: list[ModelMessage],
                           ttl: int, max_messages: int) -> None:
        # Conserva sólo los últimos N mensajes, cortando en un ModelRequest para no
        # dejar una respuesta de herramienta huérfana al inicio.
        if len(messages) > max_messages:
            messages = messages[-max_messages:]
            while messages and getattr(messages[0], "kind", "") != "request":
                messages = messages[1:]
        await self.r.set(
            f"conv:{conversation_id}:messages",
            ModelMessagesTypeAdapter.dump_json(messages),
            ex=ttl,
        )

    async def append_transcript(self, conversation_id: str, item: dict[str, Any], ttl: int) -> None:
        """Transcripción legible (pregunta/respuesta/fuentes) para que la UI recupere el chat."""
        key = f"conv:{conversation_id}:transcript"
        await self.r.rpush(key, json.dumps(item, ensure_ascii=False))
        await self.r.expire(key, ttl)

    async def get_transcript(self, conversation_id: str) -> list[dict[str, Any]]:
        items = await self.r.lrange(f"conv:{conversation_id}:transcript", 0, -1)
        return [json.loads(i) for i in items]

    async def delete_conversation(self, conversation_id: str) -> None:
        await self.r.delete(f"conv:{conversation_id}:messages", f"conv:{conversation_id}:transcript")

    # ---------- caché de respuestas (modo pregunta única) ----------
    @staticmethod
    def answer_key(question: str, backend: str) -> str:
        h = hashlib.sha256(f"{backend}|{_norm(question)}".encode()).hexdigest()
        return f"answer:{h}"

    async def get_answer(self, question: str, backend: str) -> dict[str, Any] | None:
        raw = await self.r.get(self.answer_key(question, backend))
        return json.loads(raw) if raw else None

    async def set_answer(self, question: str, backend: str, payload: dict[str, Any], ttl: int) -> None:
        await self.r.set(self.answer_key(question, backend), json.dumps(payload, ensure_ascii=False), ex=ttl)

    async def clear_answers(self) -> int:
        n = 0
        async for k in self.r.scan_iter(match="answer:*"):
            await self.r.delete(k)
            n += 1
        return n

    # ---------- caché de embeddings de consultas ----------
    async def get_embedding(self, text: str) -> list[float] | None:
        raw = await self.r.get("emb:" + hashlib.sha256(_norm(text).encode()).hexdigest())
        return json.loads(raw) if raw else None

    async def set_embedding(self, text: str, vec: list[float]) -> None:
        await self.r.set("emb:" + hashlib.sha256(_norm(text).encode()).hexdigest(),
                         json.dumps(vec), ex=60 * 60 * 24 * 7)

    # ---------- rate limit simple por IP (ventana fija de 1 minuto) ----------
    async def allow(self, ip: str, limit: int) -> bool:
        key = f"rl:{ip}"
        n = await self.r.incr(key)
        if n == 1:
            await self.r.expire(key, 60)
        return n <= limit
