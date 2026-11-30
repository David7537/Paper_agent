"""OpenSearch: índice vectorial + BM25 y búsqueda híbrida (normalización min-max + media ponderada)."""
import time
from typing import Any

from opensearchpy import AsyncOpenSearch, NotFoundError

from .cache import Cache
from .config import Settings
from .models_client import ModelsClient


def index_body(dim: int) -> dict[str, Any]:
    return {
        "settings": {
            "index": {"knn": True, "number_of_shards": 1, "number_of_replicas": 0},
            "analysis": {"analyzer": {"default": {"type": "english"}}},
        },
        "mappings": {
            "properties": {
                "chunk_id": {"type": "keyword"},
                "doc_id": {"type": "keyword"},
                "kind": {"type": "keyword"},            # text | table | figure
                "text": {"type": "text"},               # texto contextualizado (con encabezados)
                "raw_text": {"type": "text", "index": False},
                "section": {"type": "keyword"},
                "headings": {"type": "keyword"},
                "pages": {"type": "integer"},
                "embedding": {
                    "type": "knn_vector",
                    "dimension": dim,
                    "method": {"name": "hnsw", "engine": "lucene", "space_type": "cosinesimil"},
                },
            }
        },
    }


class PaperSearch:
    def __init__(self, settings: Settings, models: ModelsClient, cache: Cache | None = None):
        self.s = settings
        self.models = models
        self.cache = cache
        self.client = AsyncOpenSearch(hosts=[settings.opensearch_url], timeout=60)

    async def close(self) -> None:
        await self.client.close()

    async def ensure_pipeline(self) -> None:
        body = {
            "description": "Hybrid BM25 + kNN",
            "phase_results_processors": [{
                "normalization-processor": {
                    "normalization": {"technique": "min_max"},
                    "combination": {
                        "technique": "arithmetic_mean",
                        "parameters": {"weights": [self.s.hybrid_weight_bm25, self.s.hybrid_weight_knn]},
                    },
                }
            }],
        }
        await self.client.transport.perform_request(
            "PUT", f"/_search/pipeline/{self.s.hybrid_pipeline}", body=body
        )

    async def ensure_index(self, recreate: bool = False) -> None:
        exists = await self.client.indices.exists(index=self.s.opensearch_index)
        if exists and recreate:
            await self.client.indices.delete(index=self.s.opensearch_index)
            exists = False
        if not exists:
            await self.client.indices.create(index=self.s.opensearch_index, body=index_body(self.s.embed_dim))

    async def count(self) -> int:
        try:
            r = await self.client.count(index=self.s.opensearch_index)
            return int(r["count"])
        except NotFoundError:
            return 0

    async def get_meta(self) -> dict[str, Any] | None:
        try:
            r = await self.client.get(index=self.s.opensearch_meta_index, id="paper")
            return r["_source"]
        except NotFoundError:
            return None

    async def _query_vector(self, query: str) -> list[float]:
        if self.cache and (v := await self.cache.get_embedding(query)):
            return v
        v = (await self.models.embed([query], "query"))[0]
        if self.cache:
            await self.cache.set_embedding(query, v)
        return v

    async def search(self, query: str, top_k: int | None = None) -> tuple[list[dict[str, Any]], dict[str, float]]:
        """Búsqueda híbrida + rerank opcional. Devuelve (hits, tiempos_ms)."""
        top_k = top_k or self.s.top_k
        n_cand = max(self.s.retrieve_candidates, top_k)
        timings: dict[str, float] = {}

        t0 = time.perf_counter()
        vec = await self._query_vector(query)
        timings["embed_ms"] = (time.perf_counter() - t0) * 1000

        t1 = time.perf_counter()
        body = {
            "size": n_cand,
            "_source": {"excludes": ["embedding"]},
            "query": {
                "hybrid": {
                    "queries": [
                        {"match": {"text": {"query": query}}},
                        {"knn": {"embedding": {"vector": vec, "k": n_cand}}},
                    ]
                }
            },
        }
        res = await self.client.search(
            index=self.s.opensearch_index, body=body, params={"search_pipeline": self.s.hybrid_pipeline}
        )
        timings["opensearch_ms"] = (time.perf_counter() - t1) * 1000
        hits = [{**h["_source"], "score": h["_score"]} for h in res["hits"]["hits"]]

        if self.s.rerank_enabled and len(hits) > 1:
            t2 = time.perf_counter()
            ranked = await self.models.rerank(query, [h["text"] for h in hits], top_k)
            timings["rerank_ms"] = (time.perf_counter() - t2) * 1000
            if ranked:
                hits = [{**hits[r["index"]], "rerank_score": r["score"]} for r in ranked]
        return hits[:top_k], timings
