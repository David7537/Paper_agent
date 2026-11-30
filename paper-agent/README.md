# Paper Agent: agente de preguntas sobre un survey Q1

Agente RAG que responde preguntas sobre **un artículo tipo survey**. Tiene dos modos de UI (**conversación** y **pregunta única**) y un panel **/admin** con estadísticas: tokens de entrada y salida, pregunta y respuesta, tiempos promedio, p50 y p95, comparativa por modelo, aciertos de caché y feedback.

## Dónde se usa cada tecnología del stack

| # | Tecnología | Uso en el proyecto |
|---|---|---|
| 1 | **Redis** | Historial de cada conversación (mensajes de Pydantic AI serializados), caché de respuestas del modo pregunta única, caché de embeddings de consultas y rate limit por IP. |
| 2 | **PostgreSQL** | Tabla `interactions` con cada pregunta: respuesta, tokens in/out, tiempos (total, recuperación y LLM), fuentes, errores y feedback. De aquí sale `/admin`. |
| 3 | **vLLM** | Sirve **Qwen2.5-VL-7B-Instruct** con API compatible con OpenAI. Tiene dos usos: (a) describir las figuras del PDF durante la ingesta y (b) funcionar como LLM alternativo del agente, seleccionable en la UI. |
| 4 | **Ollama** | Sirve **nemotron-3-nano** (LLM por defecto del agente, con tool calling). |
| 5 | **Docker** | Todo el stack corre con Docker Compose, con perfiles para GPU, vLLM y ngrok. |
| 6 | **OpenSearch** | Índice de fragmentos con BM25 y kNN (HNSW). Usa **búsqueda híbrida** con un *search pipeline* de normalización min-max y media ponderada. |
| 7 | **React** | UI (Vite + React Router): `/` con chat o caja de pregunta, y `/admin` con KPIs, gráficas (Recharts) e historial. |
| 8 | **Pydantic AI** | Agente con herramientas `search_paper` y `paper_outline`. También da el conteo de tokens (`RunUsage`) y maneja el historial de mensajes. |
| 9 | **Hugging Face** | **Nemotron-3-Embed-1B** (embeddings) y **llama-nemotron-rerank-1b-v2** (reranking) con `transformers` y `sentence-transformers`. También el tokenizer del chunker y los pesos de Qwen para vLLM. |
| 10 | **ngrok** | Túnel público para la demo (perfil `public`). Opcionalmente sirve para exponer un vLLM que corre en otra máquina con GPU. |
| 11 | **Docling** | Convierte el PDF (layout, encabezados, tablas y figuras), hace el *hybrid chunking* por estructura y tokens, y obtiene la descripción de figuras con el VLM. |

## Artículos incluidos

| Archivo | Survey | Revista | Licencia |
|---|---|---|---|
| `survey1_rag_aigc_dse2026.pdf` | Zhao, P., Zhang, H., Yu, Q. *et al.* **Retrieval-Augmented Generation for AI-Generated Content: A Survey.** | *Data Science and Engineering* 11:1–29 (2026), Springer. doi:10.1007/s41019-025-00335-5 | CC BY-NC-ND 4.0 |
| `survey2_rag_llm_acm_csur2026.pdf` | Huang, Y., Huang, J. X. **A Survey on Retrieval-Augmented Text Generation for Large Language Models.** | *ACM Computing Surveys* 58(12), Art. 300 (2026). doi:10.1145/3805774 | CC BY 4.0 |

Las dos revistas son Q1. Ambos artículos son de acceso abierto y se incluyen sin modificaciones, como permite su licencia.

**Preguntas de ejemplo**, sirven para cualquiera de los dos (también están en `scripts/preguntas.txt`):
- ¿Qué taxonomía o clasificación de RAG propone el survey?
- ¿Cuáles son las etapas de un sistema RAG según los autores?
- ¿Qué benchmarks y métricas de evaluación de RAG se mencionan?
- ¿Cuáles son las limitaciones actuales y las direcciones futuras?

## Arquitectura

```mermaid
flowchart LR
  U[Usuario / navegador] -->|https| NG[ngrok]
  NG --> FE[React + nginx :3000]
  FE -->|/api| API[FastAPI + Pydantic AI :8080]
  API <-->|historial, caché, rate limit| R[(Redis)]
  API -->|bitácora y stats| PG[(PostgreSQL)]
  API -->|búsqueda híbrida| OS[(OpenSearch)]
  API -->|embed / rerank| M[models: HF Nemotron embed + rerank]
  API -->|LLM| OL[Ollama: nemotron-3-nano]
  API -->|LLM alterno| VL[vLLM: Qwen2.5-VL-7B]
  subgraph Ingesta one-shot
    PDF[PDF survey] --> DL[Docling] -->|figuras| VL
    DL -->|chunks| M
    DL -->|índice| OS
  end
```

**Flujo de una pregunta**
1. Rate limit (Redis) y, en el modo pregunta única, revisión de la caché (Redis).
2. **Pre-recuperación:** se calcula el embedding de la pregunta (con caché), se hace la búsqueda híbrida en OpenSearch (20 candidatos) y el **rerank** deja los 5 mejores fragmentos, etiquetados `[S1]…[S5]`.
3. El agente de Pydantic AI responde citando `[S#]`. Si le falta evidencia, llama `search_paper` con consultas en inglés. Para preguntas de estructura usa `paper_outline`.
4. Se registra en PostgreSQL: tokens (`result.usage`), latencia total, tiempo de recuperación, tiempo del LLM, llamadas a herramientas y fuentes.

## Requisitos de hardware

| Escenario | Qué corre | Notas |
|---|---|---|
| **Mac (Apple Silicon) / laptop sin GPU NVIDIA** | Todo menos vLLM. Ollama con `nemotron-3-nano:4b`. | Docker en Mac **no tiene acceso a la GPU**. Lo recomendable es correr **Ollama nativo** (usa Metal) y poner `OLLAMA_BASE_URL=http://host.docker.internal:11434/v1`. Los modelos HF de 1B corren en CPU; la ingesta de un survey tarda unos minutos. |
| **PC/servidor con GPU NVIDIA ≥ 16–24 GB** | Todo, incluido vLLM | Usa `docker-compose.gpu.yml`. Con 12–16 GB, cambia a `Qwen/Qwen2.5-VL-7B-Instruct-AWQ`. |
| **Híbrido** | App en la Mac y vLLM en una máquina con GPU (laboratorio, Colab, etc.) | En la máquina con GPU: `vllm serve Qwen/Qwen2.5-VL-7B-Instruct --enable-auto-tool-choice --tool-call-parser hermes` y `ngrok http 8000`. En `.env`: `VLLM_BASE_URL=https://xxxx.ngrok-free.app/v1`. |

> El model card de Nemotron-3-Embed declara soporte oficial para GPUs Ampere, Hopper y Blackwell en Linux. En CPU funciona con `attn_implementation="sdpa"` en float32, pero es más lento. Si su máquina batalla, pueden cambiar `EMBED_MODEL` por otro modelo de HF (por ejemplo `BAAI/bge-m3` con `EMBED_DIM=1024`) **y volver a correr la ingesta**.

## Cómo probarlo paso a paso

Solo se necesita **Docker Desktop** (macOS, Windows o Linux). No hace falta instalar Python, Node ni las bases de datos: todo corre en contenedores.

### 0. Requisitos
- **Docker Desktop** instalado y abierto.
- Memoria asignada a Docker de **10–12 GB o más**. En Mac se cambia en *Settings → Resources*. En Windows se crea `C:\Users\<usuario>\.wslconfig` con estas líneas, luego se corre `wsl --shutdown` y se reinicia Docker:
  ```
  [wsl2]
  memory=12GB
  ```
- Unos **20 GB libres** en disco, para imágenes y modelos.
- **Solo en Windows:** OpenSearch requiere este ajuste. Se corre una vez en PowerShell, y de nuevo cada vez que se reinicie Docker:
  ```powershell
  wsl -d docker-desktop sysctl -w vm.max_map_count=262144
  ```

### 1. Configurar
Abrir una terminal en la carpeta del proyecto.

| macOS / Linux | Windows (PowerShell) |
|---|---|
| `cp .env.example .env` | `copy .env.example .env` |

Editar `.env` y cambiar `ADMIN_TOKEN`, que es la contraseña de `/admin`. `HF_TOKEN` y `NGROK_AUTHTOKEN` son opcionales.

### 2. Levantar el stack
```bash
docker compose up -d --build
```
Con GPU NVIDIA y vLLM:
```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml --profile vllm up -d --build
```
**La primera vez tarda unos 20–40 min**, porque descarga imágenes, los modelos de Hugging Face (~5 GB) y nemotron-3-nano (~3 GB). Para revisar el avance:
```bash
docker compose ps                 # esperar a que models, opensearch y api estén "healthy"/"running"
docker compose logs -f models     # ver la descarga de modelos (Ctrl+C para salir)
```

### 3. Cargar el artículo (ingesta)
El proyecto incluye **dos surveys Q1** en `data/papers/`. Se carga **uno a la vez**: `--recreate` borra el índice anterior y deja solo el artículo elegido.

**Opción 1:** RAG para contenido generado por IA (Data Science and Engineering, 29 págs.)
```bash
docker compose run --rm ingest /data/papers/survey1_rag_aigc_dse2026.pdf --recreate
```

**Opción 2:** RAG de texto para LLMs (ACM Computing Surveys, 38 págs.)
```bash
docker compose run --rm ingest /data/papers/survey2_rag_llm_acm_csur2026.pdf --recreate
```

Para cambiar de artículo basta con correr el otro comando. Las rutas se escriben igual en Windows, porque son rutas dentro del contenedor.

- La ingesta tarda **10–15 min en CPU**, sobre todo la etapa `[embed]`. Al terminar imprime `[ok] '<título>' listo`.
- **Si Docker tiene menos de 16 GB de memoria**, conviene liberar RAM antes de la ingesta con `docker compose stop ollama api`. Al terminar se vuelve a levantar todo con `docker compose up -d`.
- La ingesta también genera `data/processed/<pdf>.md` (el survey convertido a Markdown por Docling), útil para revisar qué se extrajo.
- Para usar otro PDF, se copia a `data/papers/` y se usa el mismo comando con su nombre.

### 4. Usarlo
- **http://localhost:3000**: UI de preguntas (conversación o pregunta única). En CPU, cada respuesta tarda de ~20 s a 2 min.
- **http://localhost:3000/admin**: estadísticas. Pide el `ADMIN_TOKEN`.
- **http://localhost:8080/api/health**: estado del sistema (artículo indexado, modelos cargados, backends disponibles).

### 5. Exponer con ngrok (opcional)
Requiere `NGROK_AUTHTOKEN` en `.env`.
```bash
docker compose --profile public up -d ngrok
```
La URL pública `https://….ngrok-free.app` aparece en **http://localhost:4040**.

### 6. Apagar
```bash
docker compose down        # los datos y modelos se conservan; el siguiente arranque tarda segundos
docker compose down -v     # borra TODO (índice, base de datos, modelos descargados)
```

### Si algo falla
```bash
docker compose ps
docker compose logs --tail=50 api models opensearch
```
Ver también la sección *Notas y problemas comunes* al final.

### Acelerar en Mac (opcional)
Docker en Mac no usa la GPU. Para respuestas varias veces más rápidas:
1. Instalar Ollama nativo desde ollama.com.
2. Correr `ollama pull nemotron-3-nano:4b`.
3. Agregar en `.env` la línea `OLLAMA_BASE_URL=http://host.docker.internal:11434/v1`.
4. Ejecutar `docker compose up -d`.

**Figuras con el VLM:** con `DESCRIBE_PICTURES=true`, cada figura se envía a Qwen2.5-VL y su descripción se indexa como un fragmento de tipo `figure`. Sin GPU pueden usar el mismo modelo en Ollama: `ollama pull qwen2.5vl:7b`, `VLM_BASE_URL=http://ollama:11434/v1` y `VLM_MODEL=qwen2.5vl:7b`.

**Poblar /admin y comparar modelos:**
```bash
python scripts/eval.py scripts/preguntas.txt --backend ollama
python scripts/eval.py scripts/preguntas.txt --backend vllm
```
La última pregunta del banco ("capital de Francia") es intencionalmente ajena al artículo y sirve para mostrar que el agente se niega a inventar.

## API

| Método | Ruta | Descripción |
|---|---|---|
| POST | `/api/ask` | `{question, backend?}`. Pregunta única, con caché. |
| POST | `/api/chat` | `{question, conversation_id?, backend?}`. Conversación con memoria en Redis. |
| GET/DELETE | `/api/chat/{id}` | Transcripción o borrado de una conversación. |
| POST | `/api/feedback/{id}` | `{value: 1 \| -1}` |
| GET | `/api/admin/stats?days=7` | KPIs, series de tiempo, desglose por modelo y modo, secciones más citadas. Header `x-admin-token`. |
| GET | `/api/admin/interactions?limit&offset&q` | Historial de preguntas y respuestas. |
| GET | `/api/health` | Estado general, artículo indexado y backends disponibles. |

## Estructura

```
backend/app/        FastAPI, agente Pydantic AI, búsqueda OpenSearch, Redis, PostgreSQL
backend/ingest/     Ingesta con Docling (imagen Docker aparte, trae torch)
models/             Servicio HF: /embed y /rerank
frontend/           React (Vite) + nginx
scripts/            Banco de preguntas y evaluación
```

## Notas y problemas comunes

- **Si cambian de artículo:** que sea un *survey* publicado en una revista **Q1** (verifiquen el cuartil en SCImago/JCR). Un preprint de arXiv no cuenta como Q1 si no se publicó en la revista.
- **OpenSearch no arranca:** en Linux, `sudo sysctl -w vm.max_map_count=262144`; en Windows, ver el paso 0.
- **Respuestas cortadas o sin contexto en Ollama:** aumenten `OLLAMA_CONTEXT_LENGTH`; el valor por defecto de Ollama es bajo.
- **nemotron-3-nano "piensa" antes de responder:** el razonamiento cuenta en los tokens de salida, y eso se ve en `/admin`. Las etiquetas `<think>` se quitan de la respuesta.
- **`Name or service not known` en la ingesta / `models` en `Exited (137)`:** el servicio de modelos se quedó sin memoria. Pongan `RERANK_ENABLED=false` en `.env` (ahorra ~4 GB) o denle más memoria a Docker, luego `docker compose up -d`.
- **El reranker no carga** (usa `trust_remote_code`): el servicio sigue funcionando sin él y lo reporta en `/api/health`. Para desactivarlo: `RERANK_ENABLED=false`.
- **Cambiar de modelo de embeddings o de `EMBED_DIM`** obliga a reingestar con `--recreate`.
- Seguridad de clase: OpenSearch corre sin plugin de seguridad. Lo único que se expone por ngrok es el frontend, y `/admin` pide token.
