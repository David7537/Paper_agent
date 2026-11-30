"""Configuración centralizada (Pydantic Settings). Todo se lee de variables de entorno / .env."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- Infra ---
    postgres_dsn: str = "postgresql://agent:agent@postgres:5432/agent"
    redis_url: str = "redis://redis:6379/0"
    opensearch_url: str = "http://opensearch:9200"
    opensearch_index: str = "paper_chunks"
    opensearch_meta_index: str = "paper_meta"
    hybrid_pipeline: str = "hybrid-pipeline"
    # Peso BM25 vs. vectorial en la búsqueda híbrida (deben sumar 1)
    hybrid_weight_bm25: float = 0.3
    hybrid_weight_knn: float = 0.7

    # --- Servicio de modelos Hugging Face (embeddings + reranker) ---
    models_url: str = "http://models:8001"
    embed_dim: int = 1024
    rerank_enabled: bool = True
    retrieve_candidates: int = 20  # candidatos de OpenSearch antes del rerank
    top_k: int = 5                 # fragmentos finales que ve el LLM

    # --- LLMs ---
    default_backend: str = "ollama"  # "ollama" | "vllm"
    ollama_base_url: str = "http://ollama:11434/v1"
    ollama_model: str = "nemotron-3-nano:4b"
    vllm_base_url: str = ""          # p.ej. http://vllm:8000/v1 o https://xxxx.ngrok-free.app/v1
    vllm_model: str = "Qwen/Qwen2.5-VL-7B-Instruct"
    vllm_api_key: str = "EMPTY"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 2048
    pre_retrieve: bool = True        # inyecta contexto antes de llamar al LLM (robusto con modelos chicos)

    # --- App ---
    history_ttl_seconds: int = 60 * 60 * 24
    history_max_messages: int = 20
    cache_ttl_seconds: int = 60 * 60 * 6
    rate_limit_per_minute: int = 30
    admin_token: str = "cambia-esto"
    cors_origins: str = "*"


@lru_cache
def get_settings() -> Settings:
    return Settings()
