import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from pdr_import.review import _scan_strip, build_review_workspace


class ReviewTests(unittest.TestCase):
    def test_scan_strip_shows_selected_cell_and_neighbors(self):
        image = Image.new("L", (900, 100), 255)
        page = {
            "horizontal_lines": [0, 50, 100],
            "local_vertical_lines": [[index * 100 for index in range(9)]] * 2,
        }
        strip, focus = _scan_strip(image, page, row=1, column=4)
        self.assertEqual(strip.size, (300, 50))
        self.assertEqual(focus, (100, 200))
        with self.assertRaisesRegex(ValueError, "outside the scanned grid"):
            _scan_strip(image, page, row=2, column=4)

    def test_rejects_mismatched_source_before_creating_workspace(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            questions = root / "questions.json"
            mapping = root / "mapping.json"
            ocr = root / "ocr.json"
            answer_pdf = root / "answers.pdf"
            answer_pdf.write_bytes(b"not a PDF")
            questions.write_text(json.dumps({
                "schema_version": 1, "status": "unverified", "source_sha256": "questions",
            }), encoding="utf-8")
            mapping.write_text(json.dumps({
                "status": "unverified", "questions_sha256": "other", "answers_sha256": "answers",
            }), encoding="utf-8")
            ocr.write_text(json.dumps({"status": "unverified", "source_sha256": "answers"}), encoding="utf-8")
            output = root / "review"
            with self.assertRaisesRegex(ValueError, "sources differ"):
                build_review_workspace(questions, mapping, ocr, answer_pdf, output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
