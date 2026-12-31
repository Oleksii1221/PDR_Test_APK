import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pdr_import.package import build_package
from pdr_import.review import answer_mapping_sha256


class _Pdf:
    def close(self):
        pass

    def __len__(self):
        return 2


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.questions_pdf = root / "questions.pdf"
        self.answers_pdf = root / "answers.pdf"
        self.questions_pdf.write_bytes(b"%PDF-questions")
        self.answers_pdf.write_bytes(b"%PDF-answers")
        self.questions_hash = hashlib.sha256(self.questions_pdf.read_bytes()).hexdigest()
        self.answers_hash = hashlib.sha256(self.answers_pdf.read_bytes()).hexdigest()
        self.candidate = root / "questions-candidate.json"
        self.mapping_path = root / "answers-mapped-candidate.json"
        self.review_backup = root / "review-backup.json"
        self.output = root / "package"
        (root / "illustrations").mkdir()
        (root / "illustrations" / "1-1.webp").write_bytes(b"image")
        self.candidate.write_text(json.dumps({
            "schema_version": 1, "status": "unverified", "source_sha256": self.questions_hash,
            "question_count": 2, "questions": [
                {"id": "1:1", "section": "1", "number": 1, "text": "Question one?",
                 "options": [{"number": 1, "text": "A"}, {"number": 2, "text": "B"}],
                 "image_paths": ["illustrations/1-1.webp"]},
                {"id": "1:2", "section": "1", "number": 2, "text": "Question two?",
                 "options": [{"number": 1, "text": "A"}, {"number": 2, "text": "B"}],
                 "image_paths": []},
            ],
        }), encoding="utf-8")
        self.mapping = {
            "schema_version": 1, "status": "unverified", "questions_sha256": self.questions_hash,
            "answers_sha256": self.answers_hash, "question_count": 2,
            "answers": [
                {"id": "1:1", "question_page": 1, "question_row": 0,
                 "source_page": 1, "source_row": 1, "source_column": 3},
                {"id": "1:2", "question_page": 1, "question_row": 0,
                 "source_page": 2, "source_row": 2, "source_column": 4},
            ],
        }
        self.backup = {
            "questions_sha256": self.questions_hash,
            "answers_sha256": self.answers_hash,
            "answer_mapping_sha256": answer_mapping_sha256(self.mapping),
            "saved": {
                "1:1": {"correct_option": 2, "source_page": 1, "reviewed_by": "reviewer",
                        "checked": True, "explanation": "Explanation A", "pdr_references": "1.1",
                        "explanation_checked": True, "explanation_reviewed_by": "editor"},
                "1:2": {"correct_option": 1, "source_page": 2, "reviewed_by": "reviewer",
                        "checked": True, "explanation": "Explanation B", "pdr_references": "2.1",
                        "explanation_checked": True, "explanation_reviewed_by": "editor"},
            },
        }
        self._write_reviews()

    def _write_reviews(self):
        self.mapping_path.write_text(json.dumps(self.mapping), encoding="utf-8")
        self.review_backup.write_text(json.dumps(self.backup), encoding="utf-8")

    def _build(self):
        with patch("pdr_import.package.pdfium.PdfDocument", return_value=_Pdf()):
            return build_package(
                self.candidate, self.mapping_path, self.questions_pdf, self.answers_pdf,
                self.review_backup, self.output,
            )

    def test_builds_complete_package_with_image(self):
        package = self._build()
        self.assertEqual(package["question_count"], 2)
        self.assertEqual(package["questions"][0]["correct_option"], 2)
        self.assertEqual(package["questions"][0]["explanation_reviewed_by"], "editor")
        self.assertEqual((self.output / "illustrations" / "1-1.webp").read_bytes(), b"image")
        self.assertEqual(json.loads((self.output / "dataset.json").read_text())["status"], "reviewed_package")

    def test_builds_selected_sample_without_copying_other_rows(self):
        with patch("pdr_import.package.pdfium.PdfDocument", return_value=_Pdf()):
            package = build_package(
                self.candidate, self.mapping_path, self.questions_pdf, self.answers_pdf,
                self.review_backup, self.output, selected_ids=["1:2"],
            )
        self.assertEqual([row["id"] for row in package["questions"]], ["1:2"])
        self.assertFalse((self.output / "illustrations" / "1-1.webp").exists())

    def test_unresolved_source_bound_answer_cannot_be_packaged(self):
        issue = {(self.questions_hash, self.answers_hash): {"1:1"}}
        with patch.dict("pdr_import.package.UNRESOLVED_ANSWER_IDS", issue):
            with self.assertRaisesRegex(ValueError, "Unresolved answer issue"):
                self._build()
            with patch("pdr_import.package.pdfium.PdfDocument", return_value=_Pdf()):
                package = build_package(
                    self.candidate, self.mapping_path, self.questions_pdf, self.answers_pdf,
                    self.review_backup, self.output, selected_ids=["1:2"],
                )
        self.assertEqual([row["id"] for row in package["questions"]], ["1:2"])

    def test_selected_sample_still_requires_its_review(self):
        del self.backup["saved"]["1:2"]
        self._write_reviews()
        with patch("pdr_import.package.pdfium.PdfDocument", return_value=_Pdf()):
            with self.assertRaisesRegex(ValueError, "Selected reviews"):
                build_package(
                    self.candidate, self.mapping_path, self.questions_pdf, self.answers_pdf,
                    self.review_backup, self.output, selected_ids=["1:2"],
                )
        self.assertFalse(self.output.exists())

    def test_rejects_old_review_after_mapping_changes(self):
        self.mapping["answers"][0]["source_column"] = 4
        self._write_reviews()
        with self.assertRaisesRegex(ValueError, "answer-cell mapping"):
            self._build()
        self.assertFalse(self.output.exists())

    def test_rejects_missing_answer_without_writing(self):
        del self.backup["saved"]["1:2"]
        self._write_reviews()
        with self.assertRaisesRegex(ValueError, "1 missing"):
            self._build()
        self.assertFalse(self.output.exists())

    def test_rejects_out_of_range_answer(self):
        self.backup["saved"]["1:1"]["correct_option"] = 3
        self._write_reviews()
        with self.assertRaisesRegex(ValueError, "outside available options"):
            self._build()
        self.assertFalse(self.output.exists())

    def test_requires_confirmation_and_explanation(self):
        self.backup["saved"]["1:1"]["checked"] = False
        self._write_reviews()
        with self.assertRaisesRegex(ValueError, "scan confirmation"):
            self._build()
        self.backup["saved"]["1:1"]["checked"] = True
        self.backup["saved"]["1:1"]["explanation"] = ""
        self._write_reviews()
        with self.assertRaisesRegex(ValueError, "Missing explanation"):
            self._build()

    def test_rejects_unreviewed_explanation_draft(self):
        self.backup["saved"]["1:1"]["explanation_checked"] = False
        self._write_reviews()
        with self.assertRaisesRegex(ValueError, "has not been reviewed"):
            self._build()
        self.assertFalse(self.output.exists())

    def test_rejects_wrong_pdf(self):
        self.questions_pdf.write_bytes(b"%PDF-wrong")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self._build()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
