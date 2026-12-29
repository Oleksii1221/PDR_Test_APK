import json
from pathlib import Path
import tempfile
import unittest

from pdr_import.diff import compare_candidates


def write_candidate(directory: Path, *, text: str, image: bytes, answer: int,
                    answer_hash: str = "ahash", answer_column: int = 1) -> None:
    directory.mkdir()
    (directory / "illustrations").mkdir()
    (directory / "illustrations/1.webp").write_bytes(image)
    rows = [{
        "id": "1:1", "section": "1", "number": 1, "text": text,
        "options": [{"number": 1, "text": "One"}, {"number": 2, "text": "Two"}],
        "image_paths": ["illustrations/1.webp"],
    }]
    (directory / "questions-candidate.json").write_text(json.dumps({
        "schema_version": 1, "status": "unverified", "source_sha256": "qhash",
        "question_count": 1, "questions": rows,
    }), encoding="utf-8")
    (directory / "answers-mapped-candidate.json").write_text(json.dumps({
        "schema_version": 1, "status": "unverified", "questions_sha256": "qhash",
        "answers_sha256": answer_hash, "question_count": 1,
        "answers": [{"id": "1:1", "candidate_option": answer,
                     "source_page": 1, "source_row": 0, "source_column": answer_column}],
    }), encoding="utf-8")


class DiffTests(unittest.TestCase):
    def test_flags_text_image_and_ocr_suggestion_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = root / "old"
            new = root / "new"
            write_candidate(old, text="Old wording", image=b"old image", answer=1)
            write_candidate(new, text="New wording", image=b"new image", answer=2)
            report = compare_candidates(old, new)
            self.assertEqual(report["status"], "unverified_diff")
            self.assertEqual(report["changed_question_count"], 1)
            self.assertEqual(set(report["changes"][0]["kinds"]), {
                "text_changed", "illustrations_changed", "ocr_answer_changed",
            })

    def test_identical_candidates_have_no_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = root / "old"
            new = root / "new"
            write_candidate(old, text="Same", image=b"same", answer=1)
            write_candidate(new, text="Same", image=b"same", answer=1)
            self.assertEqual(compare_candidates(old, new)["changed_question_count"], 0)

    def test_changed_answer_cell_requires_review_even_with_same_pdf_and_digit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old, new = root / "old", root / "new"
            write_candidate(old, text="Same", image=b"same", answer=1, answer_column=3)
            write_candidate(new, text="Same", image=b"same", answer=1, answer_column=1)
            report = compare_candidates(old, new)
            self.assertEqual(report["changes"][0]["kinds"], ["answer_cell_changed"])
            self.assertEqual(report["requires_answer_review_ids"], ["1:1"])
            self.assertFalse(report["requires_full_answer_review"])

    def test_new_answer_scan_requires_review_even_when_ocr_is_identical(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = root / "old"
            new = root / "new"
            write_candidate(old, text="Same", image=b"same", answer=1, answer_hash="old")
            write_candidate(new, text="Same", image=b"same", answer=1, answer_hash="new")
            report = compare_candidates(old, new)
            self.assertEqual(report["changed_question_count"], 0)
            self.assertTrue(report["answer_pdf_changed"])
            self.assertTrue(report["requires_full_answer_review"])


if __name__ == "__main__":
    unittest.main()
