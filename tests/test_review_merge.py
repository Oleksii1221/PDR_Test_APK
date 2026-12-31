"""Merged reviews must preserve approvals without manufacturing new ones."""

import json
from pathlib import Path
import tempfile
import unittest

from pdr_import.review_merge import merge_review_backups


class MergeReviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.review_dir = self.root / "review"
        self.review_dir.mkdir()
        self.workspace = {
            "schema_version": 1, "status": "unverified", "question_count": 2,
            "questions_sha256": "questions", "answers_sha256": "answers",
            "answer_mapping_sha256": "mapping", "questions": [
                {"id": "1:1", "source_page": 1, "options": [{"number": 1}, {"number": 2}]},
                {"id": "1:2", "source_page": 1, "options": [{"number": 1}, {"number": 2}]},
            ],
        }
        self._write(self.review_dir / "review-data.json", self.workspace)
        self.checked = {"correct_option": 2, "source_page": 1, "checked": True,
                        "reviewed_by": "scan reviewer"}

    @staticmethod
    def _write(path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def _backup(self, name, saved, *, answers="answers"):
        path = self.root / name
        self._write(path, {"questions_sha256": "questions", "answers_sha256": answers,
                           "answer_mapping_sha256": "mapping", "saved": saved})
        return path

    def test_combines_distinct_reviews_and_prefers_approved_explanation(self):
        checked_explanation = {**self.checked, "explanation": "Original reason",
                               "pdr_references": "PDR 1.10", "explanation_checked": True,
                               "explanation_reviewed_by": "editor"}
        first = self._backup("first.json", {"1:1": checked_explanation})
        second = self._backup("second.json", {
            "1:1": {**self.checked, "explanation": "Original reason",
                    "pdr_references": "older draft", "explanation_checked": False},
            "1:2": self.checked,
        })
        output = self.root / "merged.json"
        result = merge_review_backups(self.review_dir, [first, second], output)
        result_backup = json.loads(output.read_text(encoding="utf-8"))
        merged = result_backup["saved"]
        self.assertEqual(result["reviewed_answers"], 2)
        self.assertEqual(result["reviewed_explanations"], 1)
        self.assertEqual(result["superseded_unapproved_drafts"], 1)
        self.assertEqual(merged["1:1"]["pdr_references"], "PDR 1.10")
        self.assertNotIn("explanation_checked", merged["1:2"])
        self.assertEqual(result_backup["reviewer"], "")

    def test_rejects_conflicting_answers_without_writing(self):
        first = self._backup("first.json", {"1:1": self.checked})
        second = self._backup("second.json", {"1:1": {**self.checked, "correct_option": 1}})
        output = self.root / "merged.json"
        with self.assertRaisesRegex(ValueError, "Conflicting reviewed answers"):
            merge_review_backups(self.review_dir, [first, second], output)
        self.assertFalse(output.exists())

    def test_rejects_other_answer_pdf_without_writing(self):
        first = self._backup("first.json", {"1:1": self.checked})
        second = self._backup("second.json", {"1:2": self.checked}, answers="changed")
        output = self.root / "merged.json"
        with self.assertRaisesRegex(ValueError, "does not match workspace"):
            merge_review_backups(self.review_dir, [first, second], output)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
