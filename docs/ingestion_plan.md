# MinerU to Milvus Ingestion Plan

## Goal

Build the PDF RAG ingestion path as:

`MinerU output -> semantic chunking -> OpenAI embeddings -> Milvus collection`

## Input Assumptions

- Raw annual-report PDFs are stored in `data/reports/`
- MinerU parsed outputs are stored under `data/mineru/`
- The loader accepts both legacy `content_list.json` and official `{original_filename}_content_list.json`

## Pipeline

### 1. Discover report documents

- Read all files from `data/reports/`
- Infer:
  - `doc_id`
  - `bank`
  - `year`
  - `report_type`
  - `source_priority`

### 2. Load MinerU structured output

- For each PDF document, load:
  - `data/mineru/<doc_id>/content_list.json`
  - `data/mineru/<stem>/<stem>_content_list.json`
  - any recursive match for `*_content_list.json` under `data/mineru/`
- Parse block types such as:
  - `title`
  - `text`
  - `list`
  - `table`
  - `table_caption`
  - `table_footnote`

### 3. Build RAG chunks

- Merge adjacent text blocks inside the same section
- Merge:
  - `table_caption + table + table_footnote`
- Preserve:
  - `page_start`
  - `page_end`
  - `section_title`
  - `chunk_kind`
  - `metric_tags`

### 4. Dense embedding

- Model: `text-embedding-3-small`
- Generate one dense vector for each chunk

### 5. Create Milvus collection

- Collection name: `finance_reports_v1`
- Fields and indexes are defined in `docs/milvus_schema.md`

### 6. Insert rows

For each chunk, insert:

- metadata fields
- raw text
- dense embedding

Sparse BM25 vectors are not generated client-side.
Milvus derives them from the `text` field through its built-in BM25 function.

## Operational Command

After dependencies and environment variables are ready:

```powershell
.\.venv\Scripts\python -m finance_rag.app.index_reports
```

## Required Environment Variables

```powershell
$env:OPENAI_API_KEY="..."
$env:FINANCE_RAG_ENABLE_MILVUS="true"
$env:FINANCE_RAG_MILVUS_URI="http://localhost:19530"
$env:FINANCE_RAG_MILVUS_COLLECTION="finance_reports_v1"
$env:FINANCE_RAG_EMBED_MODEL="text-embedding-3-small"
```

## Retrieval Path

At query time:

1. rewrite metric terms
2. build metadata filter
3. run hybrid search:
   - dense semantic search
   - sparse BM25 search
4. weighted rerank
5. return chunk evidence
6. let the agent/domain layer compute comparisons

## Notes

- This pipeline intentionally does not keep a `pypdf` parsing path.
- MinerU is the required PDF structure source.
- Milvus is the primary retrieval backend.
