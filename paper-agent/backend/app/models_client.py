"""Cliente HTTP del servicio `models` (embeddings y reranker de Hugging Face)."""
import httpx


class ModelsClient:
    def __init__(self, base_url: str, timeout: float = 300.0):
        self.http = httpx.AsyncClient(base_url=base_url, timeout=timeout)

    async def close(self) -> None:
        await self.http.aclose()

    async def embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        """input_type: 'query' o 'document' (el modelo Nemotron usa prefijos distintos)."""
        r = await self.http.post("/embed", json={"texts": texts, "input_type": input_type})
        r.raise_for_status()
        return r.json()["embeddings"]

    async def rerank(self, query: str, passages: list[str], top_n: int) -> list[dict] | None:
        """Devuelve [{index, score}] ordenado, o None si el reranker no está disponible."""
        try:
            r = await self.http.post("/rerank", json={"query": query, "passages": passages, "top_n": top_n})
            if r.status_code == 503:
                return None
            r.raise_for_status()
            return r.json()["results"]
        except httpx.HTTPError:
            return None

    async def health(self) -> dict:
        r = await self.http.get("/health", timeout=5)
        r.raise_for_status()
        return r.json()
