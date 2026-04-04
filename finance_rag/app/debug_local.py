from __future__ import annotations

import logging
import os
from pathlib import Path

import uvicorn

from finance_rag.env import load_project_env


LOGGER = logging.getLogger(__name__)


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )

    root = _project_root()
    load_project_env(root / ".env")
    os.chdir(root)

    host = os.getenv("FINANCE_RAG_BACKEND_HOST", "127.0.0.1")
    port = int(os.getenv("FINANCE_RAG_BACKEND_PORT", "8000"))

    from finance_rag.app.api import app

    LOGGER.info("Starting backend debug entrypoint host=%s port=%s", host, port)
    uvicorn.run(app, host=host, port=port, log_level="info", reload=False)


if __name__ == "__main__":
    main()
