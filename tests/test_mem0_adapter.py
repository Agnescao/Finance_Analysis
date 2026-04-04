import unittest

from finance_rag.memory.mem0_adapter import Mem0MemoryAdapter


class Mem0AdapterTests(unittest.TestCase):
    def test_build_mem0_context_uses_user_scoped_agent_id(self) -> None:
        context = Mem0MemoryAdapter._build_mem0_context("alice")

        self.assertEqual(
            context,
            {
                "user_id": "alice",
                "agent_id": "finance-rag:alice",
            },
        )

    def test_build_mem0_filters_use_and_scope(self) -> None:
        filters = Mem0MemoryAdapter._build_mem0_filters("bob")

        self.assertEqual(
            filters,
            {
                "AND": [
                    {"user_id": "bob"},
                    {"agent_id": "finance-rag:bob"},
                ]
            },
        )


if __name__ == "__main__":
    unittest.main()
