"""Isolated, synthetic transport and source-identity checks."""

import importlib.util
import unittest
from pathlib import Path

from memory_book import MemoryBook
from memory_book.topic_recall import recall

SPEC = importlib.util.spec_from_file_location(
    "topic_transport", Path(__file__).parents[1] / "ai_memory_book_service.py"
)
service = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(service)


class TopicTransportTests(unittest.TestCase):
    def setUp(self):
        self.store = service.PrecisionMemStore()
        self.addCleanup(self.store.close)

    def put(self, key, content, tags=(), owner="librarian"):
        self.store.add(
            {
                "user_id": owner,
                "text": content,
                "metadata": {"scope": "cards", "beliefId": key},
                "aliases": list(tags),
            }
        )

    def get(self, text):
        return self.store.search(
            {"user_id": "librarian", "scope": "cards", "query": text}
        )["results"]

    def test_cited_order_scores_text_and_opaque_keys(self):
        self.put("A", "Frost protection notice.")
        self.put("B", "Frost protection for trees.", ["frost protection"])
        self.put("C", "Frost protection for herbs.", ["frost protection"])
        self.put(
            "D", "Frost protection in another archive.", ["frost protection"], "other"
        )
        project = service._identity("pmb_user_", "librarian")
        with MemoryBook(self.store.path) as book:
            native = recall(
                book,
                "frost protection",
                labels=self.store._labels,
                project=project,
                chapter=self.store._chapters[project, "cards"],
                limit=20,
            )
        expected = [
            {
                "memory": hit["text"],
                "score": hit["score"],
                "id": self.store._session_beliefs[
                    project, hit["source_refs"][0]["session_id"]
                ],
            }
            for hit in native["results"]
        ]
        self.assertEqual({row["id"] for row in expected}, {"B", "C"})
        self.assertEqual(self.get("frost protection"), expected)

    def test_overwrite_omitted_labels_reset_and_absent_terms(self):
        self.put("A", "Lime tree advice.", ["lime", "zygomorphic"])
        self.put("B", "Lime tree catalogue.")
        self.assertEqual([r["id"] for r in self.get("lime")], ["A"])
        self.assertEqual(self.get("zygomorphic"), [])
        self.put("A", "Lime tree advice revised.")
        self.assertEqual({r["id"] for r in self.get("lime")}, {"A", "B"})
        self.store.reset()
        self.assertEqual(self.store._labels, {})
        self.assertEqual(self.get("lime"), [])
