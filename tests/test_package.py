import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pdr_import.package import build_package


class _Pdf:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def __len__(self):
        return 2


def _csv(path: Path, headings: list[str], records: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(headings)
        writer.writerows(records)


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.questions_pdf = root / "questions.pdf"
        self.answers_pdf = root / "answers.pdf"
        self.questions_pdf.write_bytes(b"%PDF-questions")
        self.answers_pdf.write_bytes(b"%PDF-answers")
        self.candidate = root / "questions-candidate.json"
        (root / "illustrations").mkdir()
        (root / "illustrations" / "1-1.webp").write_bytes(b"image")
        self.candidate.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "status": "unverified",
                    "source_sha256": hashlib.sha256(self.questions_pdf.read_bytes()).hexdigest(),
                    "question_count": 2,
                    "questions": [
                        {
                            "id": "1:1",
                            "section": "1",
                            "number": 1,
                            "text": "Question one?",
                            "options": [
                                {"number": 1, "text": "A"},
                                {"number": 2, "text": "B"},
                            ],
                            "image_paths": ["illustrations/1-1.webp"],
                        },
                        {
                            "id": "1:2",
                            "section": "1",
                            "number": 2,
                            "text": "Question two?",
                            "options": [
                                {"number": 1, "text": "A"},
                                {"number": 2, "text": "B"},
                            ],
                            "image_paths": [],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.reviewed = root / "reviewed.csv"
        self.explanations = root / "explanations.csv"
        self.output = root / "package"
        self.answer_rows = [["1:1", "2", "1", "reviewer"], ["1:2", "1", "2", "reviewer"]]
        self.explanation_rows = [["1:1", "Explanation A", "1.1"], ["1:2", "Explanation B", "2.1"]]
        self._write_csvs()

    def _write_csvs(self):
        _csv(self.reviewed, ["id", "correct_option", "source_page", "reviewed_by"], self.answer_rows)
        _csv(self.explanations, ["id", "explanation", "pdr_references"], self.explanation_rows)

    def _build(self):
        with patch("pdr_import.package.pdfium.PdfDocument", return_value=_Pdf()):
            return build_package(
                self.candidate,
                self.questions_pdf,
                self.answers_pdf,
                self.reviewed,
                self.explanations,
                self.output,
            )

    def test_builds_complete_package_with_image(self):
        package = self._build()
        self.assertEqual(package["question_count"], 2)
        self.assertEqual(package["questions"][0]["correct_option"], 2)
        self.assertEqual((self.output / "illustrations" / "1-1.webp").read_bytes(), b"image")
        self.assertEqual(json.loads((self.output / "dataset.json").read_text())["status"], "reviewed_package")

    def test_rejects_missing_answer_without_writing(self):
        self.answer_rows.pop()
        self._write_csvs()
        with self.assertRaisesRegex(ValueError, "1 missing"):
            self._build()
        self.assertFalse(self.output.exists())

    def test_rejects_out_of_range_answer(self):
        self.answer_rows[0][1] = "3"
        self._write_csvs()
        with self.assertRaisesRegex(ValueError, "outside available options"):
            self._build()
        self.assertFalse(self.output.exists())

    def test_rejects_wrong_pdf(self):
        self.questions_pdf.write_bytes(b"%PDF-wrong")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self._build()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
