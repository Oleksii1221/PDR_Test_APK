from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from pdr_import.visual_digits import suggest_visual_digits


class _Rendered:
    def to_pil(self):
        return Image.new("L", (900, 100), 255)


class _Page:
    def render(self, scale):
        return _Rendered()


class _Pdf:
    def __init__(self, path):
        pass

    def __len__(self):
        return 1

    def __getitem__(self, index):
        return _Page()

    def close(self):
        pass


class VisualSuggestionsTests(unittest.TestCase):
    def test_crosschecks_ocr_without_promoting_shape_guess(self):
        questions = {"source_sha256": "questions", "questions": [
            {"id": f"1:{number}", "options": [{"number": 1}, {"number": 2}]}
            for number in range(1, 7)
        ]}
        ocr = {"status": "unverified", "source_sha256": "answers", "pages": [{}]}
        mapping = {"status": "unverified", "answers_sha256": "answers",
                   "questions_sha256": "questions", "answers": [
                       {"id": f"1:{number}", "source_page": 1, "source_row": 0,
                        "source_column": number, "candidate_option": value, "flags": []}
                       for number, value in enumerate((1, 1, 2, 2, 2, 2), start=1)
                   ]}
        one = np.zeros(768, dtype=np.float32)
        two = np.ones(768, dtype=np.float32)
        with patch("pdr_import.visual_digits._sha256", return_value="answers"), \
                patch("pdr_import.visual_digits.pdfium.PdfDocument", _Pdf), \
                patch("pdr_import.visual_digits._glyph", side_effect=[one, one, two, two, one, None]):
            result = suggest_visual_digits(Path("answers.pdf"), ocr, questions, mapping)
        self.assertEqual(result["answers"][4]["candidate_option"], 2)
        self.assertEqual(result["answers"][4]["visual_crosscheck_option"], 1)
        self.assertIn("visual_ocr_disagreement", result["answers"][4]["flags"])
        self.assertIn("ocr_without_visible_glyph", result["answers"][5]["flags"])
        self.assertGreaterEqual(result["visual_ocr_disagreement_count"], 1)
        self.assertEqual(result["ocr_without_visible_glyph_count"], 1)
        self.assertNotIn("visual_crosscheck_option", mapping["answers"][4])

    def test_adds_unverified_suggestion_without_promoting_answer(self):
        questions = {"source_sha256": "questions", "questions": [
            {"id": f"1:{number}", "options": [{"number": 1}, {"number": 2}]}
            for number in range(1, 5)
        ]}
        ocr = {"status": "unverified", "source_sha256": "answers", "pages": [{}]}
        mapping = {"status": "unverified", "answers_sha256": "answers",
                   "questions_sha256": "questions", "answers": [
                       {"id": f"1:{number}", "source_page": 1, "source_row": 0,
                        "source_column": number, "candidate_option": value, "flags": []}
                       for number, value in enumerate((1, 2, 2, None), start=1)
                   ]}
        one = np.zeros(768, dtype=np.float32)
        two = np.ones(768, dtype=np.float32)
        with patch("pdr_import.visual_digits._sha256", return_value="answers"), \
                patch("pdr_import.visual_digits.pdfium.PdfDocument", _Pdf), \
                patch("pdr_import.visual_digits._glyph", side_effect=[one, two, two, two]):
            result = suggest_visual_digits(Path("answers.pdf"), ocr, questions, mapping)
        self.assertIsNone(result["answers"][3]["candidate_option"])
        self.assertEqual(result["answers"][3]["visual_candidate_option"], 2)
        self.assertEqual(result["visual_suggestion_count"], 1)
        self.assertIn("visual_suggestion_only", result["answers"][3]["flags"])
        self.assertNotIn("visual_candidate_option", mapping["answers"][3])


if __name__ == "__main__":
    unittest.main()
