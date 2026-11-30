"""Ingesta del artículo: PDF → Docling → chunks → embeddings (HF) → OpenSearch.

Uso (dentro de Docker):
    docker compose run --rm ingest /data/papers/survey1_rag_aigc_dse2026.pdf --recreate

Docling extrae texto, encabezados, tablas y figuras. Si DESCRIBE_PICTURES=true, cada figura se
manda a un VLM (Qwen2.5-VL servido por vLLM, o qwen2.5vl en Ollama) por la API compatible con
OpenAI y su descripción se indexa como un chunk más, así el agente puede responder sobre figuras.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import hashlib
import json
import os
import time
from pathlib import Path

import httpx
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, PictureDescriptionApiOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from opensearchpy import AsyncOpenSearch
from opensearchpy.helpers import async_bulk

from app.config import get_settings
from app.models_client import ModelsClient
from app.search import PaperSearch

FIG_PROMPT = (
    "Describe this figure from a scientific survey paper in 3-5 sentences. "
    "Mention its type (diagram, taxonomy, chart, table image), the main components or axes, "
    "and the key takeaway. Transcribe important labels."
)


def env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "si", "sí"}


def build_converter() -> DocumentConverter:
    opts = PdfPipelineOptions()
    opts.do_ocr = env_bool("DOCLING_OCR", False)       # los PDFs de arXiv/editorial ya traen texto
    opts.do_table_structure = True
    describe = env_bool("DESCRIBE_PICTURES", False)
    # Las imágenes de figuras sólo se necesitan para mandarlas al VLM; sin eso ahorramos mucha RAM.
    opts.generate_picture_images = describe
    opts.images_scale = 2.0 if describe else 1.0

    if describe:
        base = os.environ["VLM_BASE_URL"].rstrip("/")
        opts.enable_remote_services = True
        opts.do_picture_description = True
        opts.picture_description_options = PictureDescriptionApiOptions(
            url=f"{base}/chat/completions",
            params={"model": os.getenv("VLM_MODEL", "Qwen/Qwen2.5-VL-7B-Instruct"),
                    "max_completion_tokens": 300, "temperature": 0.1},
            headers={"Authorization": f"Bearer {os.getenv('VLLM_API_KEY', 'EMPTY')}"},
            prompt=FIG_PROMPT,
            timeout=180,
        )
        print(f"[docling] descripción de figuras con VLM en {base}")
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})


def lbl(item) -> str:
    label = getattr(item, "label", "")
    return str(getattr(label, "value", label))


def picture_description(pic) -> str | None:
    meta = getattr(pic, "meta", None)
    if meta is not None and getattr(meta, "description", None) is not None:
        return meta.description.text
    for ann in getattr(pic, "annotations", []) or []:  # API antigua de docling
        if getattr(ann, "kind", "") == "description":
            return ann.text
    return None


def build_chunks(doc, doc_id: str) -> list[dict]:
    tok_name = os.getenv("CHUNK_TOKENIZER", "sentence-transformers/all-MiniLM-L6-v2")
    max_tokens = int(os.getenv("CHUNK_MAX_TOKENS", "512"))
    chunker = HybridChunker(
        tokenizer=HuggingFaceTokenizer.from_pretrained(model_name=tok_name, max_tokens=max_tokens),
        merge_peers=True,
    )
    chunks: list[dict] = []
    for i, ch in enumerate(chunker.chunk(dl_doc=doc)):
        pages = sorted({p.page_no for it in ch.meta.doc_items for p in (it.prov or [])})
        labels = {lbl(it) for it in ch.meta.doc_items}
        headings = ch.meta.headings or []
        chunks.append({
            "chunk_id": f"{doc_id}-t{i:04d}",
            "doc_id": doc_id,
            "kind": "table" if any("table" in lb for lb in labels) else "text",
            "text": chunker.contextualize(chunk=ch),  # incluye encabezados: mejor recuperación
            "raw_text": ch.text,
            "section": headings[-1] if headings else "Front matter",
            "headings": headings,
            "pages": pages,
        })

    for j, pic in enumerate(doc.pictures):
        caption = pic.caption_text(doc) or ""
        desc = picture_description(pic) or ""
        if not (caption or desc):
            continue
        pages = sorted({p.page_no for p in (pic.prov or [])})
        text = f"Figure {j + 1}. {caption}\n\nVisual description: {desc}".strip()
        chunks.append({
            "chunk_id": f"{doc_id}-f{j:03d}", "doc_id": doc_id, "kind": "figure",
            "text": text, "raw_text": text, "section": f"Figure {j + 1}",
            "headings": [], "pages": pages,
        })
    return chunks


def outline(doc) -> list[str]:
    secs = []
    for item, _ in doc.iterate_items():
        if lbl(item) == "section_header":
            t = item.text.strip()
            if t and t not in secs:
                secs.append(t)
    return secs


async def embed_with_retry(models: ModelsClient, texts: list[str], tries: int = 30) -> list[list[float]]:
    """Si el servicio `models` se reinicia (p. ej. por falta de memoria), espera y reintenta."""
    for attempt in range(1, tries + 1):
        try:
            return await models.embed(texts, "document")
        except httpx.HTTPError as e:
            print(f"[embed] el servicio models no responde ({e.__class__.__name__}); "
                  f"reintento {attempt}/{tries} en 10 s ...")
            await asyncio.sleep(10)
    raise RuntimeError("El servicio models no respondió. Revisa: docker compose ps -a models")


async def main(pdf: Path, recreate: bool) -> None:
    s = get_settings()
    t0 = time.perf_counter()
    doc_id = hashlib.sha1(pdf.read_bytes()).hexdigest()[:10]

    print(f"[docling] convirtiendo {pdf.name} ...")
    result = build_converter().convert(str(pdf))
    doc = result.document
    out_dir = Path("/data/processed")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{pdf.stem}.md").write_text(doc.export_to_markdown(), encoding="utf-8")
    (out_dir / f"{pdf.stem}.json").write_text(json.dumps(doc.export_to_dict()), encoding="utf-8")
    print(f"[docling] listo en {time.perf_counter() - t0:.1f}s · páginas={doc.num_pages()} "
          f"· tablas={len(doc.tables)} · figuras={len(doc.pictures)}")

    chunks = build_chunks(doc, doc_id)
    title = next((t.text for t in doc.texts if lbl(t) == "title"), pdf.stem)
    sections, num_pages = outline(doc), doc.num_pages()
    del result, doc  # libera la memoria de Docling antes de calcular embeddings
    gc.collect()
    print(f"[chunks] {len(chunks)} fragmentos "
          f"({sum(c['kind'] == 'table' for c in chunks)} tablas, {sum(c['kind'] == 'figure' for c in chunks)} figuras)")

    models = ModelsClient(s.models_url, timeout=900)
    bs = int(os.getenv("EMBED_BATCH", "16"))
    t1 = time.perf_counter()
    for k in range(0, len(chunks), bs):
        batch = chunks[k:k + bs]
        vecs = await embed_with_retry(models, [c["text"] for c in batch])
        for c, v in zip(batch, vecs):
            c["embedding"] = v
        print(f"[embed] {min(k + bs, len(chunks))}/{len(chunks)}")
    print(f"[embed] {time.perf_counter() - t1:.1f}s")

    search = PaperSearch(s, models)
    await search.ensure_index(recreate=recreate)
    await search.ensure_pipeline()
    client: AsyncOpenSearch = search.client
    actions = ({"_index": s.opensearch_index, "_id": c["chunk_id"], "_source": c} for c in chunks)
    ok, errors = await async_bulk(client, actions, refresh=True, raise_on_error=False)
    print(f"[opensearch] indexados={ok} errores={len(errors) if isinstance(errors, list) else errors}")

    await client.index(index=s.opensearch_meta_index, id="paper", refresh=True, body={
        "doc_id": doc_id, "title": title, "source": pdf.name, "num_pages": num_pages,
        "sections": sections, "num_chunks": len(chunks),
        "ingested_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    await search.close()
    await models.close()
    print(f"[ok] '{title}' listo en {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--recreate", action="store_true", help="borra y recrea el índice")
    a = ap.parse_args()
    asyncio.run(main(a.pdf, a.recreate))
