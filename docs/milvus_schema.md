# Milvus Schema v1

## Collection

- Name: `finance_reports_v1`
- Purpose: store MinerU-parsed annual-report chunks for hybrid retrieval

## Fields

```text
chunk_id           VARCHAR(128)   primary key
doc_id             VARCHAR(64)
bank               VARCHAR(64)
year               INT64
report_type        VARCHAR(32)
source_type        VARCHAR(16)
file_name          VARCHAR(256)
source_path        VARCHAR(512)
page_start         INT64
page_end           INT64
page_label         VARCHAR(64)
section_title      VARCHAR(256)
chunk_kind         VARCHAR(64)
metric_tags        VARCHAR(512)
source_priority    INT64
has_table          BOOL
has_numbers        BOOL
text               VARCHAR(65535)
dense_embedding    FLOAT_VECTOR
sparse_embedding   SPARSE_FLOAT_VECTOR
```

## Embedding and Sparse Function

- Dense embedding model: `text-embedding-3-small`
- Dense embedding dim: `1536`
- Sparse field generation: Milvus built-in BM25 function on `text`

## Indexes

### Dense index

- Field: `dense_embedding`
- Type: `HNSW`
- Metric: `COSINE`
- Params:
  - `M = 32`
  - `efConstruction = 200`

### Sparse index

- Field: `sparse_embedding`
- Type: `SPARSE_INVERTED_INDEX`
- Metric: `BM25`
- Params:
  - `inverted_index_algo = DAAT_MAXSCORE`
  - `bm25_k1 = 1.2`
  - `bm25_b = 0.75`

## Retrieval Strategy

- Hybrid retrieval with:
  - dense semantic search over `dense_embedding`
  - sparse BM25 search over `sparse_embedding`
- Default weighted ranker:
  - dense weight `0.7`
  - sparse weight `0.3`

## Metadata Filtering

Recommended filters:

- `source_type == "pdf"`
- `bank in ["Citi", "Standard Chartered"]`
- `year in [2024, 2025]`

For comparison questions, retrieval should still be split into multiple sub-queries by:

- bank
- year
- metric

