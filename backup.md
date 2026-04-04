# Finance RAG

Minimal project skeleton for a finance RAG chatbot built around four layers:

- `finance_rag.agent`
- `finance_rag.memory`
- `finance_rag.rag`
- `finance_rag.app`

## Current state

This repository currently contains:

- Requirement analysis in `docs/requirements_analysis.md`
- Official source reports in `data/reports/`
- A runnable Python skeleton with real PDF parsing and cached retrieval

The code is structured to support a later swap from local mock components to:

- `LlamaIndex` for indexing and agent orchestration
- `Mem0` for user preference memory
- `Streamlit` for the UI

## Quick start

Create the virtual environment with Python 3.12.2:

```powershell
C:\Users\LeiCao\python312\python.exe -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -r requirements.txt
```

`requirements.txt` now includes `mineru[all]==3.0.7`, which is compatible with Python 3.12.x and enables local PDF parsing through MinerU.

Run the CLI demo:

```powershell
.\.venv\Scripts\python -m finance_rag.app.cli



  .\scripts\start_backend_local.ps1                                                                                                                                                                                                 
                                                                                                                                                                                                                                    
  .\scripts\start_frontend_local.ps1  


                                                                                                                                                                                                                                   
  cd D:\PythonProject\Finance_Rag                                                                                                                                                                                                   
  .\scripts\stop_backend_local.ps1                                                                                                                                                                                                  
                                                                                                                                                                                                                                    
  cd D:\PythonProject\Finance_Rag
  .\scripts\stop_frontend_local.ps1 

chunking，indexing，retrieval

 用法：

  .\scripts\index_report.ps1 standard-chartered-2025-annual-report

citi-2025-annual-report
citi-2024-annual-report
standard-chartered-2024-annual-report

```

The current version:

- discovers report files from `data/reports`
- parses PDF pages and caches extracted text in `data/index_cache`
- stores structured user preferences in `data/user_memory.json`
- asks clarifying questions for broad finance-comparison prompts
- returns markdown responses with chunk-level excerpts and source files
- can call MinerU locally to parse PDFs into `data/mineru/` when indexing

Run the Streamlit app:

```powershell
.\.venv\Scripts\streamlit run finance_rag\app\streamlit_app.py
```

## Local debugging

For backend debugging, do not debug `scripts/start_backend_local.ps1` directly. That script only prepares environment variables and then starts `uvicorn`.

Use the Python debug entrypoint instead:

```powershell
.\.venv\Scripts\python -m finance_rag.app.debug_local
```

It loads project runtime config from the repository root `.env` file and starts the backend on `http://127.0.0.1:8000`.

If you use VS Code, the repository now includes the launch configuration `Finance RAG Backend (Local Debug)`.

If you use PyCharm, open `finance_rag/app/debug_local.py` and start Debug on that file.

Recommended breakpoints:

- `finance_rag/app/api.py`: `/chat` and `/chat/stream`
- `finance_rag/agent/service.py`: `FinanceChatAgent.chat`
- `finance_rag/app/factory.py`: `build_agent`

Enable the hybrid Mem0 adapter:

```powershell
$env:FINANCE_RAG_ENABLE_MEM0='true'
$env:MEM0_API_KEY='your-key'
```

The app also auto-loads project-level variables from the repository root `.env` file when Python starts.

Key runtime variables now typically live in `.env`, including:

- `FINANCE_RAG_LLM_MODEL`
- `FINANCE_RAG_LLM_API_KEY`
- `FINANCE_RAG_LLM_BASE_URL`
- `FINANCE_RAG_EMBED_MODEL`
- `FINANCE_RAG_EMBED_API_KEY`
- `FINANCE_RAG_EMBED_BASE_URL`
- `FINANCE_RAG_EMBED_DIM`
- `FINANCE_RAG_MINERU_CMD`
- `FINANCE_RAG_MINERU_TIMEOUT_SEC`
- `FINANCE_RAG_MINERU_MAX_RETRIES`
- `FINANCE_RAG_MINERU_RETRY_BACKOFF_SEC`

Parse PDFs with MinerU only:

```powershell
.\.venv\Scripts\python -m finance_rag.app.parse_reports
```

Index reports into Milvus. If a PDF does not already have a MinerU output file, the indexing command will run MinerU automatically:

```powershell
.\.venv\Scripts\python -m finance_rag.app.index_reports
```

Optional MinerU environment variables:

```powershell
$env:FINANCE_RAG_ENABLE_MINERU='true'
$env:FINANCE_RAG_MINERU_BACKEND='pipeline'
$env:FINANCE_RAG_MINERU_METHOD='auto'
$env:FINANCE_RAG_MINERU_LANG='en'
$env:FINANCE_RAG_MINERU_FORCE_REPARSE='false'
```

## Environment notes

This repository is now pinned to Python 3.12.x. The checked-in dependency versions are aligned with the previously verified package set and remain compatible with Python 3.12.2.
MinerU is pinned at `3.0.7` and is used through its CLI in `pipeline` mode by default, which is the pure-CPU backend recommended when GPU acceleration is not available.

## Planned next steps

1. Add metric extraction for revenue, net profit, and growth rates.
2. Add bank-specific metric mappings and comparison tables.
3. Upgrade the memory layer from structured heuristics to stronger semantic preference recall.
4. Add tests for retrieval ranking, clarification logic, and financial comparison outputs.
