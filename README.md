# Lumen

Lumen is a medical document explainer. Upload a blood report or prescription (PDF/image), and it runs OCR → entity parsing → LLM analysis → structured result with plain-English explanations. Built as a FastAPI backend with async workers and a React/Vite frontend.

## Architecture

```mermaid
flowchart TB
    UI["Frontend (React/Vite)"] --> API["Backend API (FastAPI)"]

    subgraph Backend
        API --> Routes["API Routes"]
        Routes --> Services["Application Services"]

        Services --> Classifier["Document Classifier"]
        Classifier --> Tier0["Tier 0 — Digital PDF<br/>(pdfplumber + line-classifier parser)"]
        Classifier --> Tier1["Tier 1 — Structural OCR<br/>(PaddleOCR PPStructure)"]
        Classifier --> Tier2["Tier 2 — Vision LLM<br/>(GPT-4o / Qwen2-VL / Gemini)"]

        Tier0 --> Validator["Medical Validator<br/>(physiological hard limits)"]
        Tier1 --> Validator
        Tier2 --> Validator

        Validator --> Ontology["Ontology Normalizer<br/>(LOINC canonicalisation + unit conversion)"]
        Ontology --> ExplainLLM["Explanation LLM<br/>(Groq / OpenAI / Llama)"]

        Services --> RAG[("pgvector — RAG")]
        ExplainLLM --> RAG

        Services --> Infra["Infrastructure"]
        Infra --> DB[("PostgreSQL")]
        Infra --> Cache[("Redis")]
        Infra --> Storage[("S3")]
    end

    subgraph Workers
        Worker["Async Worker"] --> Services
    end

    subgraph Training ["Training — offline"]
        Collectors["Data Collectors<br/>(PubMed + synthetic via Groq)"] --> Corpus["DAPT Corpus<br/>(41k records)"]
        Corpus --> Finetune["Kaggle / Unsloth QLoRA<br/>OpenBioLLM-8B"]
        Finetune --> HFHub["HuggingFace Hub<br/>PrajwalAmte/lumen-medical-8b"]
    end
```

## What lives where

**Backend** ([backend/app](backend/app))

| Area | Module | Responsibility |
|---|---|---|
| API | [api/routes](backend/app/api/routes) | `upload`, `status`, `result`, `admin` — validation and response shaping only |
| Worker | [workers/processor.py](backend/app/workers/processor.py) | Pulls jobs (Redis + DB poll), runs the pipeline with a timeout, recovers crashed jobs |
| Job state | [services/job_store.py](backend/app/services/job_store.py) | Repository for every job transition (atomic claim, advance, complete, fail, requeue) |
| Pipeline | [services/pipeline.py](backend/app/services/pipeline.py) | extract → parse → normalize → validate → explain → reconcile; no DB or queue knowledge |
| Text extraction | [services/ocr.py](backend/app/services/ocr.py), [structural_ocr.py](backend/app/services/structural_ocr.py), [vision_extractor.py](backend/app/services/vision_extractor.py), [document_classifier.py](backend/app/services/document_classifier.py) | PDF text layer, Tesseract, PaddleOCR tables, vision LLM |
| Parsing | [services/parser/](backend/app/services/parser) | `lines` (row type), `aliases` (test names), `reader` (value/unit/flag/range), `scoring`, `medicines`, `patient` |
| Units | [services/units.py](backend/app/services/units.py) | Unit spelling, OCR repair, cell-count scaling — shared by parser, ontology, validator |
| Normalization | [services/ontology.py](backend/app/services/ontology.py) | Converts values *and* printed ranges to catalog units; sex-specific typical ranges |
| Validation | [services/medical_validator.py](backend/app/services/medical_validator.py) | Physiological hard limits, unit coherence, inter-test consistency |
| Explanation | [services/llm.py](backend/app/services/llm.py), [llm_providers/](backend/app/services/llm_providers) | Retry + fallback; template-method providers (OpenAI-compatible: Groq/OpenAI; Llama) |
| Reconciliation | [services/reconciler.py](backend/app/services/reconciler.py) | Extraction is ground truth for values/ranges/flags; LLM text only; drops hallucinations |
| Patient-facing errors | [core/errors.py](backend/app/core/errors.py) | Every failure message a patient can see |
| Catalogs | [catalog/](backend/app/catalog) | Tests, medicines (RxNorm), synonyms, units |
| Schema | [alembic/versions/0001_initial_schema.py](backend/alembic/versions/0001_initial_schema.py) | Single migration: jobs, results, pgvector knowledge base |

**Frontend** ([frontend/src](frontend/src)) — pages (`Upload`, `Processing`, `Result`), hooks (`useJobStatus` polling, `useResult` fetching), presentational components, and the Axios client in `api/`.

**Training** ([training/](training/)) — offline data collection and fine-tuning for OpenBioLLM-8B.

## Technical details

### Backend stack

- **Framework**: FastAPI + Uvicorn
- **Database**: PostgreSQL via SQLAlchemy + Alembic migrations
- **Cache / Queue**: Redis (result cache + BRPOP job queue with DB-poll fallback)
- **Storage**: AWS S3 (`STORAGE_TYPE=s3`)
- **OCR — 4-tier pipeline**: (1) pdfplumber native text for digital PDFs → (2) PaddleOCR PPStructure for clean scanned tables → (3) Tesseract PSM-3 fallback → (4) Vision LLM (GPT-4o / Gemini / Qwen2-VL) for degraded or multi-modal pages (`pytesseract`, `pdfplumber`, `pdf2image`, `paddleocr`, `Pillow`)
- **Extraction pipeline**: `DocumentClassifier` routes each document to the right tier; `MedicalValidator` rejects physiologically impossible values; `OntologyNormalizer` maps all names to canonical LOINC IDs and converts units before anything reaches the LLM
- **LLM — explanation only**: The LLM never sees raw OCR text. It receives a validated, structured `ExtractionResult` and explains it. Provider layer is pluggable — Groq (default), OpenAI, or local Llama/Ollama
- **Vision providers**: Pluggable tier for complex/degraded pages — OpenAI (`gpt-4o`), Gemini (`gemini-1.5-flash`), or local Ollama (`qwen2-vl:7b`). Section-aware prompts per page type (lab table, ECG, echo, demographics)
- **RAG**: pgvector (PostgreSQL extension) + Jina AI embeddings (`jina-embeddings-v3`, 512 dims) — disabled by default; enable after running `python scripts/index_catalogs.py`
- **Scheduler**: APScheduler — periodic job expiry and file cleanup

### Docker services

Five containers managed by `docker-compose.yml`:

| Container | Image | Port |
|---|---|---|
| `lumen-api` | custom (FastAPI) | 8000 |
| `lumen-worker` | custom (async worker) | — |
| `lumen-ui` | custom (nginx/React) | 3000 |
| `lumen-postgres` | pgvector/pgvector:pg15 | — |
| `lumen-redis` | redis:7-alpine | — |

### API endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/upload` | API key | Accept PDF/JPEG/PNG ≤10 MB, create and queue a job |
| `GET` | `/status/{job_id}` | API key | Job progress and current stage |
| `GET` | `/result/{job_id}` | API key | Final structured result (cache-first) |
| `GET` | `/health` | — | Liveness check |
| `POST` | `/admin/cleanup` | Admin token (`X-Admin-Token`) | Trigger job expiry and file cleanup |

### Worker pipeline

```
1. Download (S3 or local storage)
2. Classify + extract (tier-routed, per page)
   └── Tier 0: pdfplumber text layer (pages with a real text layer)
   └── Tier 1: PaddleOCR PPStructure for ruled tables
   └── Tier 1b: Tesseract (EXIF-rotated, upscaled, Otsu-binarised)
   └── Tier 2: Vision LLM with section-aware prompts
3. Parse               →  longest-alias matching, value/unit/flag/range reader, patient sex
4. Normalize           →  OntologyNormalizer (unit conversion of value AND printed range,
                          cell-count scaling, sex-specific typical ranges)
5. Validate            →  MedicalValidator (hard limits in canonical units, unit coherence,
                          inter-test logic)
6. RAG retrieval       →  pgvector nearest-neighbour search
7. Explain             →  LLM receives ExtractionResult JSON, not raw text
8. Reconcile           →  extraction is ground truth for values, ranges, abnormal flags;
                          LLM text kept only for matching tests; hallucinations dropped
9. Sanitize + Store    →  result_sanitizer → DB + Redis
```

- CPU-bound steps (OCR, parsing, validation) run in a `ThreadPoolExecutor`
- LLM call is fully async
- Up to `WORKER_CONCURRENCY` jobs run concurrently (default: 4)
- Jobs are claimed atomically (queued → processing), so the Redis consumer and DB poller never double-process
- Each job is capped at `JOB_TIMEOUT_SEC`; crash-looping jobs fail after `MAX_JOB_ATTEMPTS`
- Watchdog re-queues jobs stuck in `processing` on startup and on every poll cycle
- DB-poll loop catches jobs that never reached Redis; the app keeps working (degraded) if Redis is down
- Failures carry a plain-language reason (locked PDF, unreadable photo, too many pages) shown in the UI
- Rejected values (failed hard limits) surface as `extraction_warnings` in the result — visible to the user, not silently discarded

### Medical catalogs

- **Tests**: Comprehensively expanded lab test coverage across CBC, LFT, KFT, lipid, thyroid, diabetes, cardiac, hormones, vitamins, tumour markers, autoimmune, coagulation, infectious disease, and specialist panels — with reference ranges, LOINC mappings, and clinical metadata
- **Medicines**: 494 drugs pulled from RxNorm (60 ATC classes) with Indian brand name mappings
- **Synonyms / Units**: auto-generated normalisation maps (1 468 synonyms, 75 unit mappings)
- **Ontology**: LOINC-aligned canonical IDs used by the normalizer for deterministic test resolution

To regenerate from source APIs:
```bash
cd backend
python scripts/ingest_rxnorm.py          # pull drugs from RxNorm
python scripts/build_catalogs.py --synonyms --units
python scripts/index_catalogs.py         # embed + index into pgvector
```

### Frontend stack

- **Framework**: React 18 + Vite + TypeScript
- **UI**: Tailwind CSS
- **Routing**: React Router
- **API client**: Axios wrapper in [frontend/src/api](frontend/src/api)

---

## Training module

Lumen fine-tunes `aaditya/Llama3-OpenBioLLM-8B` as the explanation model. The training module is entirely offline — it does not affect the running API. Fine-tuned checkpoints are published to `PrajwalAmte/lumen-medical-8b` on HuggingFace Hub and can be loaded as a drop-in Llama provider.

### Two-phase training

**Phase 1 — DAPT (Domain-Adaptive Pre-Training)**
The base model is continued pre-trained on a 41,218-record corpus of Indian medical domain text to shift the token distribution toward clinical vocabulary before task-specific training.

Corpus sources:
- PubMed abstracts filtered for Indian epidemiology (diabetes, anaemia, tuberculosis, cardiovascular disease)
- RxNorm drug descriptions canonicalised to Indian brand names and dosage forms
- Synthetic lab reports generated by `llama-3.1-8b-instant` via Groq API, simulating Indian pathology report formatting

**Phase 2 — SFT (Supervised Fine-Tuning)**
The DAPT checkpoint is fine-tuned on input/output pairs where the input is a structured `ExtractionResult` JSON (representing validated lab values) and the output is a plain-language explanation in Indian English.

SFT pairs are generated by a 3-call Groq pipeline per record:
1. Simulate an OCR extraction (raw report text)
2. Produce the structured extraction (what the deterministic pipeline would output)
3. Generate the explanation (what the fine-tuned model must learn to produce)

### Training infrastructure

- **Model**: `aaditya/Llama3-OpenBioLLM-8B` (Apache 2.0)
- **Method**: QLoRA via Unsloth (4-bit quantisation, LoRA rank 16, alpha 32)
- **Hardware**: Kaggle T4 x2 (free tier)
- **Notebook**: [training/lumen_finetune.ipynb](training/lumen_finetune.ipynb)
- **Checkpointing**: HuggingFace Hub every 50 steps (`hub_strategy="checkpoint"`)

### Data collection

```bash
cd training

# Collect PubMed abstracts (no API key needed)
python collect_all.py --pubmed

# Collect drug descriptions (no API key needed)
python collect_all.py --drugs

# Generate synthetic reports + SFT pairs (Groq free tier: ~120/day)
python collect_all.py --synthetic --count 120 --groq-key gsk_YOUR_KEY

# Deduplicate and build final DAPT corpus
python collect_all.py --deduplicate
```

Large data files (`training/data/`) are gitignored. The notebook and collectors are version-controlled.

## Configuration

Copy `backend/.env.example` to `backend/.env` and fill in the required values:

```bash
cp backend/.env.example backend/.env
```

Key variables:

| Variable | Description |
|---|---|
| `LLM_PROVIDER` | `groq` (default) \| `openai` \| `llama` |
| `GROQ_API_KEY` | Required when `LLM_PROVIDER=groq` |
| `OPENAI_API_KEY` | Required when `LLM_PROVIDER=openai` |
| `S3_BUCKET` / `AWS_*` | Required when `STORAGE_TYPE=s3` |
| `STORAGE_TYPE` | `local` (default for dev) \| `s3` |
| `RAG_ENABLED` | `false` (default) — set `true` after indexing |
| `JINA_API_KEY` | Required when `RAG_ENABLED=true` |
| `REQUIRE_API_KEY` | Enforce `X-API-Key` header on all routes |
| `ADMIN_TOKEN` | Separate token for `/admin/cleanup` (not the user API key) |
| `VISION_PROVIDER` | `openai` \| `gemini` \| `local` — activates Tier 2 extraction |
| `VISION_API_KEY` | API key for cloud vision provider |
| `VISION_ENDPOINT` | Ollama endpoint when `VISION_PROVIDER=local` (e.g. `http://localhost:11434`) |
| `VISION_MODEL` | Vision model name (e.g. `gpt-4o`, `gemini-1.5-flash`, `qwen2-vl:7b`) |

## Running locally

```bash
docker compose up -d
```

All five containers start automatically. The API is available at `http://localhost:8000`, the UI at `http://localhost:3000`.

## Use Lumen from an AI agent (MCP)

Lumen also runs as a local [MCP](https://modelcontextprotocol.io) server, so Claude Code, Claude Desktop, Cursor or any MCP host can read lab reports with Lumen's deterministic pipeline (OCR → parse → unit normalization → validation → reconciliation). The host's own model writes the explanation; Lumen supplies values it can trust.

**Reading reports** (read-only; nothing is saved):

| Tool | What it does |
|---|---|
| `analyze_report_file(path)` | Reads a local PDF/JPG/PNG: every test with value, unit, range, high/low, severity, medicines, and what to double-check. Imaging and ECG reports return their findings and impression. |
| `analyze_report_text(text, from_image=false)` | Same, for report text the user pasted or transcribed from an image |
| `view_report_images(path, pages?)` | The report's pages as images, so your agent's own vision model can read handwriting, photos and faint scans |
| `lookup_test(name)` | Reference data for one test: unit, typical ranges (male/female), meaning, common causes |
| `list_supported_tests(category?)` | The tests Lumen recognises, by category |

Results are deliberately lean: facts only, about a fifth of the tokens of the full explanation (a 12-page, 58-test report is about 1,100 tokens). Pass `include_explanations=true` for the meaning, causes and doctor questions of the abnormal values, or use `lookup_test`.

**History and trends** (opt-in; see Privacy below):

| Tool | What it does |
|---|---|
| `save_report_to_history(path or text, report_date?, label?)` | Keeps a report's values and date. The date is read from the report; pass `report_date` if none is printed. Saving the same report twice changes nothing. Values that failed validation are not saved. |
| `list_saved_reports()` | What is saved, newest first, and where |
| `get_test_history(test)` | One test across all saved reports with its trend: rising/falling/stable, change, lowest/highest, how often it was out of range |
| `history_overview()` | What changed since the previous report: biggest changes, newly out of range, back in range, out of range every time |
| `delete_saved_report(report_id or delete_all)` | Removes one report or everything |

There is also an `explain_report` prompt.

**Handwriting and photos:** when OCR finds nothing on an image page, `analyze_report_file` reports `unread_pages`. The agent then calls `view_report_images`, reads the page itself, and sends what it transcribed to `analyze_report_text(from_image=true)`, so the usual validation still runs and values are marked as read from an image. No extra cloud call is made by Lumen.

**Privacy:** the server runs entirely on your machine. It makes no LLM call, needs no API keys, and keeps the cloud vision tier off unless you set `LUMEN_MCP_ALLOW_VISION=true`. Your agent's model provider still sees the results the agent reads.

### As an Agensi / agent skill

The same pipeline ships as a skill: `SKILL.md` plus a launcher that sets up its own Python environment, with no `mcp` package needed. Build it with:

```bash
cd backend && python tools/build_skill.py   # writes dist/lumen-report-reader.zip
```

The MCP server and the skill are thin adapters over `lumen_mcp/service.py`, so they behave identically. Requirements on the user's machine: Python 3.10+, Tesseract and poppler (listed in `SKILL.md`).

**History is off until you ask for it.** Analysing a report never saves anything; only `save_report_to_history` does, and the server tells the agent to ask you first. A saved report is test values, units, ranges, status, its date, how it was read, and an optional label you chose. It is never your name, IDs, file path or report text. It lives in `~/.lumen/history.db` (change with `LUMEN_HOME`), in a folder only you can open, and never leaves your computer.

### Setup

```bash
brew install tesseract poppler          # Linux: apt install tesseract-ocr poppler-utils
cd backend
uv venv .venv && uv pip install --python .venv/bin/python -r requirements-mcp.txt
```

**Claude Code** (run from `backend/`):

```bash
claude mcp add lumen -e PYTHONPATH="$PWD" -- "$PWD/.venv/bin/python" -m lumen_mcp
```

**Claude Desktop / Cursor** (`claude_desktop_config.json` or `.cursor/mcp.json`; use absolute paths):

```json
{
  "mcpServers": {
    "lumen": {
      "command": "/absolute/path/to/Lumen/backend/.venv/bin/python",
      "args": ["-m", "lumen_mcp"],
      "env": { "PYTHONPATH": "/absolute/path/to/Lumen/backend" }
    }
  }
}
```

Then ask your agent: *"Explain my blood report at ~/Downloads/report.pdf"*.

The server code is in [backend/lumen_mcp/server.py](backend/lumen_mcp/server.py); it shares [app/services/facts.py](backend/app/services/facts.py) with the web pipeline.

## Navigating the codebase

1. **API contract** — start at [backend/app/api/routes](backend/app/api/routes) for request/response shapes
2. **Job execution** — [backend/app/workers/processor.py](backend/app/workers/processor.py) (worker loop) → [backend/app/services/pipeline.py](backend/app/services/pipeline.py) (the analysis stages) → [backend/app/services/reconciler.py](backend/app/services/reconciler.py) (final result)
3. **Extraction model** — [backend/app/models/extraction.py](backend/app/models/extraction.py) is the intermediate representation that connects all pipeline stages
4. **Tier routing** — [backend/app/services/document_classifier.py](backend/app/services/document_classifier.py) decides which extraction path each document takes
5. **Validation rules** — [backend/app/services/medical_validator.py](backend/app/services/medical_validator.py) for hard limits and inter-test logic
6. **LLM logic** — [backend/app/services/llm_providers](backend/app/services/llm_providers) for provider abstraction and explanation-only prompts
7. **Vision logic** — [backend/app/services/vision_providers](backend/app/services/vision_providers) for vision tier provider abstraction
8. **Data shapes** — [backend/app/models/schemas.py](backend/app/models/schemas.py) for all Pydantic models
9. **Frontend flow** — [frontend/src/pages](frontend/src/pages): `UploadPage → ProcessingPage → ResultPage`
10. **Fine-tuning** — [training/](training/) for data collection scripts and the Kaggle training notebook