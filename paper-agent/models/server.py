"""Servicio de modelos de Hugging Face: embeddings (Nemotron-3-Embed-1B) y reranking (llama-nemotron-rerank-1b-v2).

Endpoints:
  POST /embed   {"texts": [...], "input_type": "query"|"document"} -> {"embeddings": [[...]], "dim": N}
  POST /rerank  {"query": "...", "passages": [...], "top_n": 5}   -> {"results": [{"index", "score"}]}
  GET  /health
"""
import logging
import os
import threading
import time
from typing import Literal

import numpy as np
import torch
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sentence_transformers import SentenceTransformer
from transformers import AutoModelForSequenceClassification, AutoTokenizer

log = logging.getLogger("models")
logging.basicConfig(level=logging.INFO)

EMBED_MODEL = os.getenv("EMBED_MODEL", "nvidia/Nemotron-3-Embed-1B-BF16")
EMBED_DIM = int(os.getenv("EMBED_DIM", "1024"))           # Matryoshka: se recorta y se re-normaliza
EMBED_MAX_SEQ = int(os.getenv("EMBED_MAX_SEQ", "4096"))
RERANK_MODEL = os.getenv("RERANK_MODEL", "nvidia/llama-nemotron-rerank-1b-v2")
RERANK_ENABLED = os.getenv("RERANK_ENABLED", "true").lower() == "true"
RERANK_MAX_LEN = int(os.getenv("RERANK_MAX_LEN", "512"))

DEVICE = "cuda" if torch.cuda.is_available() else ("mps" if torch.backends.mps.is_available() else "cpu")
DTYPE = torch.bfloat16 if DEVICE == "cuda" else torch.float32

app = FastAPI(title="HF models")
_embedder: SentenceTransformer | None = None
_reranker = None
_rerank_tok = None
_rerank_error: str | None = None
_lock = threading.Lock()  # una inferencia a la vez (evita OOM en GPUs chicas)


def load_embedder() -> SentenceTransformer:
    global _embedder
    if _embedder is None:
        t = time.time()
        log.info("Cargando %s en %s (%s)", EMBED_MODEL, DEVICE, DTYPE)
        _embedder = SentenceTransformer(
            EMBED_MODEL, device=DEVICE,
            model_kwargs={"dtype": DTYPE, "attn_implementation": "sdpa"},
        )
        _embedder.max_seq_length = EMBED_MAX_SEQ
        log.info("Embedder listo en %.1fs", time.time() - t)
    return _embedder


def load_reranker():
    global _reranker, _rerank_tok, _rerank_error
    if _reranker is None and _rerank_error is None and RERANK_ENABLED:
        try:
            log.info("Cargando reranker %s", RERANK_MODEL)
            _rerank_tok = AutoTokenizer.from_pretrained(RERANK_MODEL, trust_remote_code=True, padding_side="left")
            if _rerank_tok.pad_token is None:
                _rerank_tok.pad_token = _rerank_tok.eos_token
            _reranker = AutoModelForSequenceClassification.from_pretrained(
                RERANK_MODEL, trust_remote_code=True, dtype=DTYPE
            ).eval().to(DEVICE)
            if _reranker.config.pad_token_id is None:
                _reranker.config.pad_token_id = _rerank_tok.eos_token_id
        except Exception as e:  # noqa: BLE001  (el rerank es opcional)
            _rerank_error = str(e)
            log.error("Reranker deshabilitado: %s", e)
    return _reranker


@app.on_event("startup")
def startup() -> None:
    load_embedder()
    load_reranker()


class EmbedRequest(BaseModel):
    texts: list[str]
    input_type: Literal["query", "document"] = "document"


class RerankRequest(BaseModel):
    query: str
    passages: list[str]
    top_n: int = 5


@app.post("/embed")
def embed(req: EmbedRequest):
    model = load_embedder()
    with _lock, torch.inference_mode():
        # encode_query / encode_document aplican los prompts guardados ("query: " / "passage: ")
        fn = model.encode_query if req.input_type == "query" else model.encode_document
        vecs = fn(req.texts, batch_size=8, convert_to_numpy=True, normalize_embeddings=False)
    vecs = vecs[:, :EMBED_DIM].astype(np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-12
    return {"embeddings": vecs.tolist(), "dim": int(vecs.shape[1])}


@app.post("/rerank")
def rerank(req: RerankRequest):
    model = load_reranker()
    if model is None:
        raise HTTPException(503, f"Reranker no disponible: {_rerank_error or 'deshabilitado'}")
    texts = [f"question:{req.query} \n \n passage:{p}" for p in req.passages]
    with _lock, torch.inference_mode():
        batch = _rerank_tok(texts, padding=True, truncation=True, return_tensors="pt",
                            max_length=RERANK_MAX_LEN).to(DEVICE)
        scores = model(**batch).logits.view(-1).float().cpu().tolist()
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[: req.top_n]
    return {"results": [{"index": i, "score": scores[i]} for i in order]}


@app.get("/health")
def health():
    return {"device": DEVICE, "embed_model": EMBED_MODEL, "embed_dim": EMBED_DIM,
            "embed_loaded": _embedder is not None,
            "rerank_model": RERANK_MODEL if RERANK_ENABLED else None,
            "rerank_loaded": _reranker is not None, "rerank_error": _rerank_error}
