from __future__ import annotations

from finance_rag.app.factory import build_agent
from finance_rag.config import AppSettings


def main() -> None:
    settings = AppSettings()
    agent = build_agent(settings)

    print("Finance RAG CLI")
    print("Type 'exit' to quit.")
    print(f"Reports directory: {settings.reports_dir}")
    print()

    while True:
        query = input("You: ").strip()
        if not query:
            continue
        if query.lower() in {"exit", "quit"}:
            break

        response = agent.chat(settings.default_user_id, query)
        print()
        print(response.message)
        print()


if __name__ == "__main__":
    main()
