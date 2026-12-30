import json
from pathlib import Path
import tempfile
import unittest

from pdr_import.review_carry import carry_review


def _workspace(path: Path, questions_hash: str, answers_hash: str, rows: list[dict],
               mapping_hash: str | None = None) -> None:
    path.mkdir()
    (path / "illustrations").mkdir()
    (path / "illustrations" / "1.webp").write_bytes(b"same illustration")
    (path / "review-data.json").write_text(json.dumps({
        "schema_version": 1,
        "status": "unverified",
        "questions_sha256": questions_hash,
        "answers_sha256": answers_hash,
        "answer_mapping_sha256": mapping_hash,
        "question_count": len(rows),
        "questions": rows,
    }), encoding="utf-8")


def _row(key: str) -> dict:
    return {
        "id": key, "text": "Question", "options": [
            {"number": 1, "text": "A"}, {"number": 2, "text": "B"},
        ],
        "image_paths": ["illustrations/1.webp"],
        "source_page": 1, "source_row": 2, "source_column": 3,
    }


class CarryReviewTests(unittest.TestCase):
    def test_requires_old_mapping_fingerprint_and_writes_new_one(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old, new = root / "old", root / "new"
            _workspace(old, "questions", "answers", [_row("1:1")], "old-mapping")
            _workspace(new, "questions", "answers", [_row("1:1")], "new-mapping")
            backup = root / "backup.json"
            data = {"questions_sha256": "questions", "answers_sha256": "answers",
                    "answer_mapping_sha256": "wrong-mapping", "saved": {}}
            backup.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Old backup does not match"):
                carry_review(old, backup, new, root / "rejected.json")
            data["answer_mapping_sha256"] = "old-mapping"
            backup.write_text(json.dumps(data), encoding="utf-8")
            target = root / "carried.json"
            carry_review(old, backup, new, target)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["answer_mapping_sha256"],
                             "new-mapping")

    def test_carries_only_exactly_unchanged_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = root / "old"
            new = root / "new"
            unchanged, changed = _row("1:1"), _row("1:2")
            changed_new = {**changed, "text": "Updated question"}
            _workspace(old, "old-questions", "same-answers", [unchanged, changed])
            _workspace(new, "new-questions", "same-answers", [unchanged, changed_new])
            backup = root / "old-backup.json"
            review = {"correct_option": 2, "source_page": 1, "reviewed_by": "Reviewer",
                      "checked": True, "explanation": "Own explanation", "pdr_references": "1.1",
                      "explanation_checked": True, "explanation_reviewed_by": "Editor"}
            backup.write_text(json.dumps({
                "questions_sha256": "old-questions", "answers_sha256": "same-answers",
                "reviewer": "Reviewer", "saved": {"1:1": review, "1:2": review},
            }), encoding="utf-8")
            target = root / "carried.json"
            result = carry_review(old, backup, new, target)
            carried = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(result["carried"], 1)
            self.assertEqual(set(carried["saved"]), {"1:1"})
            self.assertEqual(carried["questions_sha256"], "new-questions")
            self.assertEqual(carried["saved"]["1:1"]["explanation"], "Own explanation")
            self.assertIs(carried["saved"]["1:1"]["explanation_checked"], False)

            (new / "illustrations" / "1.webp").write_bytes(b"changed illustration")
            no_image_match = carry_review(old, backup, new, root / "no-image-match.json")
            self.assertEqual(no_image_match["carried"], 0)

    def test_keeps_explanation_approval_for_same_question_pdf(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old, new = root / "old", root / "new"
            _workspace(old, "same-questions", "same-answers", [_row("1:1")])
            _workspace(new, "same-questions", "same-answers", [_row("1:1")])
            backup = root / "backup.json"
            backup.write_text(json.dumps({
                "questions_sha256": "same-questions", "answers_sha256": "same-answers",
                "saved": {"1:1": {"correct_option": 2, "source_page": 1,
                                  "reviewed_by": "Reviewer", "checked": True,
                                  "explanation": "Own explanation", "pdr_references": "1.1",
                                  "explanation_checked": True, "explanation_reviewed_by": "Editor"}},
            }), encoding="utf-8")
            output = root / "carried.json"
            carry_review(old, backup, new, output)
            carried = json.loads(output.read_text(encoding="utf-8"))["saved"]["1:1"]
            self.assertIs(carried["explanation_checked"], True)
            self.assertEqual(carried["explanation_reviewed_by"], "Editor")

    def test_changed_answer_pdf_rejects_carryover(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old, new = root / "old", root / "new"
            _workspace(old, "questions", "old-answers", [_row("1:1")])
            _workspace(new, "questions", "new-answers", [_row("1:1")])
            backup = root / "old-backup.json"
            backup.write_text(json.dumps({
                "questions_sha256": "questions", "answers_sha256": "old-answers",
                "saved": {},
            }), encoding="utf-8")
            target = root / "carried.json"
            with self.assertRaisesRegex(ValueError, "Answer PDF changed"):
                carry_review(old, backup, new, target)
            self.assertFalse(target.exists())

    def test_changed_answer_cell_is_not_carried(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old, new = root / "old", root / "new"
            _workspace(old, "old-questions", "answers", [_row("1:1")])
            _workspace(new, "new-questions", "answers", [{**_row("1:1"), "source_column": 4}])
            backup = root / "old-backup.json"
            backup.write_text(json.dumps({
                "questions_sha256": "old-questions", "answers_sha256": "answers",
                "saved": {"1:1": {"correct_option": 2, "source_page": 1,
                                  "reviewed_by": "Reviewer", "checked": True}},
            }), encoding="utf-8")
            target = root / "carried.json"
            self.assertEqual(carry_review(old, backup, new, target)["carried"], 0)


if __name__ == "__main__":
    unittest.main()
