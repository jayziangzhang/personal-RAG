# Personal RAG — Ask Me Anything

I built this as my personal interactive resume — an AI assistant that answers questions about my background, experience, and projects in first person. Instead of handing someone a static PDF, they can just ask.

Under the hood it's a self-hosted **Advanced RAG** system built with FastAPI, ChromaDB, BM25, OpenAI Embeddings, and CrossEncoder Re-ranking, deployed on Railway via Docker with a GitHub Pages frontend.

---

## Why Advanced RAG — Not Naive RAG

A naive RAG pipeline (`Query → Vector Search → Top-K → LLM`) breaks down in practice: vague queries miss relevant documents, vector search alone struggles with names and acronyms, and noisy top-K chunks cause hallucinations.

I improved retrieval across three stages:

```
Pre-Retrieval       Retrieval            Post-Retrieval
──────────────      ─────────            ──────────────
Query Rewriting  →  Hybrid Search    →   Re-ranking
HyDE             →  Semantic + BM25  →   Context Selection
                    RRF Fusion       →   Answer Generation
```

---

## Module Breakdown

| Module | Technology | Purpose |
|---|---|---|
| **Document Loading** | LangChain TextLoader | Parse `.md` files from the knowledge base |
| **Chunking** | LangChain RecursiveCharacterTextSplitter | Split documents into chunks (size=500, overlap=50) |
| **Embedding** | `text-embedding-3-small` (OpenAI) | Convert chunks into dense vectors |
| **Vector Store** | ChromaDB (local) | Persist and search vectors |
| **BM25 Store** | `rank_bm25` | Keyword-based sparse retrieval |
| **Query Rewriting** | GPT-4o-mini | Expand and clarify user queries before retrieval |
| **HyDE** | GPT-4o-mini | Generate a hypothetical answer as an additional retrieval probe |
| **Hybrid Search** | Vector + BM25 + RRF (k=60) | Fuse semantic and keyword results by rank |
| **Re-ranking** | CrossEncoder (`cross-encoder/ms-marco-MiniLM-L-6-v2`) | Re-score top-10 candidates, keep top-3 |
| **Generation** | GPT-4o-mini | Generate grounded first-person answer |
| **API Layer** | FastAPI | `/query`, `/ingest`, `/health` endpoints |
| **Notifications** | Resend API | Email notification on each query |

---

## Data Flow — One Full Query

```
User: "What did Jay do at Manulife?"
        ↓
1. Query Rewriting
   → "Manulife GenAI RAG project, technical details, outcomes, HR assistant"
        ↓
2. HyDE
   → LLM generates a hypothetical answer → embedded as extra retrieval probe
        ↓
3. Hybrid Search
   → ChromaDB (top-20) + BM25 (top-20) → RRF fusion → top-10 candidates
        ↓
4. CrossEncoder Re-ranking
   → Score all 10 against the original query → keep top-3
        ↓
5. Answer Generation
   → GPT-4o-mini receives [original query + top-3 chunks] → first-person answer
```

---

## Project Structure

```
personal RAG/
├── knowledge_base/            # Markdown source documents
├── backend/
│   ├── main.py                # FastAPI entry point
│   ├── config.py              # Centralized config
│   ├── ingestion/
│   │   ├── loader.py          # Load .md files
│   │   └── chunker.py         # Chunking with metadata
│   ├── retrieval/
│   │   ├── embedder.py        # OpenAI embedding wrapper
│   │   ├── vector_store.py    # ChromaDB read/write
│   │   ├── bm25_store.py      # BM25 index build and query
│   │   └── hybrid.py          # RRF fusion
│   ├── advanced/
│   │   ├── query_rewriter.py  # Query rewriting
│   │   ├── hyde.py            # HyDE
│   │   └── reranker.py        # CrossEncoder re-ranking
│   ├── generation/
│   │   └── generator.py       # Answer generation
│   ├── notifications/
│   │   └── mailer.py          # Resend email notification
│   └── api/
│       └── routes.py          # FastAPI routes
└── requirements.txt
```

---

## Design Decisions

- **ChromaDB over Pinecone/Weaviate** — local-first, zero infra cost, runs inside Docker with no external dependency.
- **Query Rewriting + HyDE together** — complementary: rewriting improves the query signal; HyDE expands the retrieval surface with a richer semantic probe.
- **RRF over score normalization** — parameter-free and robust; no need to tune mixing weights between vector and BM25 scores.
- **CrossEncoder after hybrid search** — hybrid retrieval maximizes recall; CrossEncoder improves precision. Running it on top-10 candidates (not the full corpus) keeps latency under 200ms on CPU.
- **GPT-4o-mini** — fast and cheap for grounded Q&A where retrieval does the heavy lifting.

---

## Getting Started

```bash
pip install -r requirements.txt
python -m backend.ingestion.run
uvicorn backend.main:app --reload
```

## Local metrics with Prometheus

Start the API and Prometheus with Docker Compose:

```bash
docker compose up --build
```

The API container runs ingestion on startup. This requires a valid OpenAI API
key in `.env` and makes embedding requests. Once startup finishes, Prometheus
scrapes `api:8000/metrics` every 15 seconds. Its UI is available locally at
http://localhost:9090; under Status > Targets, `personal_rag` should be UP.
Prometheus data is stored in the `prometheus_data` Docker volume with a one-day
retention period. Removing that volume deletes its history.

Send a query through `/docs` or `POST /query`, then try these PromQL queries:

```promql
rag_query_requests_total
sum(rate(rag_query_requests_total[5m])) * 60
```

The first shows completed requests by HTTP status class. The second estimates
requests per minute over five minutes; it requires at least two scrapes with
samples. Metrics for a status class appear after its first request. Reloading
or restarting the API resets its counters; Prometheus retains scraped history.

### Grafana dashboard

The same Compose command starts Grafana at http://localhost:3000. Sign in with
the initial local credentials `admin` / `admin` and change the password when
prompted. The provisioned **Personal RAG Overview** dashboard uses Prometheus
and shows request rate, HTTP success rate and estimated P50/P95 latency.

Panels use a five-minute rate window. A status series is only created after its
first request, and Prometheus needs at least two scrapes of that series before
`rate()` can calculate. At low traffic, some panels may show no data; a success
rate is undefined when there are no requests in the window. Because the first
sample establishes a baseline, a request occurring before that first scrape
may not be reflected in a rate calculation.

The dashboard JSON and data source are provisioned from `monitoring/grafana/`.
Changes saved in Grafana's UI can be overwritten by the provisioned JSON; export
and update the JSON file to keep design changes in the project.

Token panels count usage reported by successful OpenAI responses for rewrite,
HyDE, generation and embeddings. The total is for the current API process and
resets on restart; it is not a billing total. API-triggered ingestion is labeled
`ingestion`, and online embedding is labeled `query_embedding`. Docker startup
ingestion and standalone scripts run in separate processes, whose counters are
not exposed by the API and therefore are not included in the dashboard. Missing
usage and failed calls cannot be counted. The per-minute panel uses a five-minute
rate window and needs at least two scrapes; new series can miss their first
increment before Prometheus sees the initial sample.

### Tracing with Tempo

Docker Compose also starts Tempo and configures the API to export traces to it.
In Grafana, open **Explore**, select **Tempo**, choose Search and run a query;
select a result to inspect the `rag.query` span and its RAG pipeline children.
Rewrite and HyDE spans appear only when enabled in the request. The trace records
step names, timings, exceptions and the user's question as a `rag.question` span
attribute. Anyone with access to traces can see questions; exception messages can
also contain sensitive details.
Tempo stores traces in a Docker volume with a 24-hour block retention period.

For a non-Docker setup, install `requirements-tracing.txt` and set
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` to an OTLP gRPC endpoint to enable export.
With the variable unset, tracing remains disabled.

### Railway deployment

Deploy four services from this repository in the same Railway project and
environment. Keep the repository root as each service's root directory.

| Service | Dockerfile | Persistent volume |
|---|---|---|
| `api` | `Dockerfile` | none required for the monitoring demo |
| `prometheus` | `monitoring/railway/Dockerfile.prometheus` | `/prometheus` |
| `tempo` | `monitoring/railway/Dockerfile.tempo` | `/var/tempo` |
| `grafana` | `monitoring/railway/Dockerfile.grafana` | `/var/lib/grafana` |

Set `RAILWAY_DOCKERFILE_PATH` on each monitoring service to its Dockerfile
path. The Prometheus configuration assumes the API's private domain is
`personal-rag.railway.internal:8000`; update `monitoring/railway/prometheus.yml` if it
differs. In the API set `OPENAI_API_KEY` and
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://tempo.railway.internal:4317` (using
the actual Tempo private domain). In Grafana set `PROMETHEUS_URL` and `TEMPO_URL`
to the corresponding private HTTP URLs on ports 9090 and 3200, and set a strong
`GF_SECURITY_ADMIN_PASSWORD` before its first start. Make only the API and the
authenticated Grafana interface public; use port 8000 and 3000 respectively.
Traces include visitors' questions, so do not enable anonymous Grafana access.
Grafana's admin initialization variables do not reset an existing volume's password.

Railway's newer private networks support IPv4; older environments may be IPv6-only
and require compatible service bind addresses. These files are a deployment
starting point; verify private connectivity and volume permissions on Railway.
