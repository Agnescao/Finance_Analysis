# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Finance RAG is a chatbot for answering questions about bank annual reports (Standard Chartered and Citi) using hybrid retrieval-augmented generation with optional memory and agent orchestration.

## Commands

```bash
# Install
pip install -e ".[full]"          # all features
pip install -r requirements.txt   # core only

# Run
python -m finance_rag.app.cli                        # interactive CLI
streamlit run finance_rag/app/streamlit_app.py       # web UI
python -m finance_rag.app.index_reports              # rebuild Milvus index

# Tests (no formal suite yet)
python finance_rag/rag/test_milvus.py                # manual Milvus smoke test
```

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | — | Required for embeddings and LLM |
| `FINANCE_RAG_MILVUS_URI` | `tcp://120.26.48.71:19530` | Milvus server |
| `FINANCE_RAG_ENABLE_MILVUS` | `true` | Toggle Milvus retrieval |
| `FINANCE_RAG_ENABLE_MEM0` | `false` | Toggle Mem0 semantic memory |
| `FINANCE_RAG_MODE` | `mock` | App mode |
| `FINANCE_RAG_LANGUAGE` | `zh` | Response language |

Full settings are in `finance_rag/config.py` (`AppSettings` dataclass).

## Architecture

**Four layers, each independently replaceable:**

```
User Query → Agent → Memory → RAG → Response
```

### Layer Responsibilities

**`finance_rag/agent/`** — Orchestration
- `service.py`: `FinanceChatAgent` — routes queries through memory → clarification → retrieval → markdown formatting
- `clarification.py`: `ClarificationPolicy` — detects ambiguous queries and generates follow-up questions

**`finance_rag/rag/`** — Retrieval & Indexing
- `milvus_hybrid.py`: Primary retriever — dense (HNSW) + sparse (BM25) weighted hybrid search with query rewriting for financial terms
- `retriever.py`: Local fallback retriever — metadata keyword scoring, no vectors needed
- `llamaindex_adapter.py`: Secondary fallback — in-memory LlamaIndex vector index
- `chunking.py`: Splits MinerU blocks into `FinancialChunk` objects; tags chunks with financial metrics (revenue, net_profit, CET1, ROTE, etc.)
- `catalog.py`: Discovers report files; infers bank/year/type from filenames
- `embeddings.py`: OpenAI embedding wrapper (`text-embedding-3-small` by default)
- `mineru_loader.py`: Loads MinerU JSON extraction outputs into `FinancialChunk` objects

**`finance_rag/memory/`** — User Preference Storage
- `service.py`: `UserPreferenceMemory` — captures language, format, entity, and year preferences from messages
- `mem0_adapter.py`: Hybrid backend — local JSON + Mem0 semantic memory (Qdrant + OpenAI)
- `local_json.py`: Simple JSON file backend (`data/user_memory.json`)

**`finance_rag/app/`** — Entry Points & Wiring
- `factory.py`: Builds the agent with fallback logic (Milvus → local, Mem0 → JSON)
- `index_reports.py`: CLI tool to ingest PDFs and populate Milvus

### Retrieval Fallback Chain

1. **Milvus Hybrid** (if `FINANCE_RAG_ENABLE_MILVUS=true` and server reachable)
2. **LlamaIndex in-memory vector** (if `OPENAI_API_KEY` set)
3. **Local metadata scoring** (always available, no external deps)

### Key Data Structures

- `ReportDocument` — report metadata (bank, year, path, priority)
- `FinancialChunk` — indexed chunk with page, section, metric tags, table flags
- `RetrievedChunk` — result chunk with score and excerpt
- `RetrievalResult` — full query result with strategy used, documents, and chunks

### Financial Metric Mappings

Banks use different terminology for the same metrics:
- **Revenue:** SC = "Operating income" / Citi = "Total revenues, net of interest expense"
- **Net Profit:** SC = "reported profit attributable to ordinary shareholders" / Citi = "Citigroup net income"

Query rewriting in `milvus_hybrid.py` expands financial terms to cover both naming conventions.

### Data Directories

- `data/reports/` — source PDF/HTML files
- `data/index_cache/` — cached MinerU outputs
- `data/mineru/` — MinerU extraction results
- `data/user_memory.json` — local user preferences



1. “在编写任何代码之前，请先描述你的方案并等待批准。如果需求不明确，在编写任何代码之前务必提出澄清问题。”

2. “如果一项任务需要修改超过 3 个文件，请先停下来，将其分解成更小的任务。”

3. “编写代码后，列出可能出现的问题，并建议相应的测试用例来覆盖这些问题。”

4. “当发现 bug 时，首先要编写一个能够重现该 bug 的测试，然后不断修复它，直到测试通过为止。”

5. “每次我纠正你之后，就在 CLAUDE.md 文件中添加一条新规则，这样就不会再发生这种情况了。”