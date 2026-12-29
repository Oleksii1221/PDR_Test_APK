import unittest
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from pdr_import.answers import detect_local_vertical_lines, recognize_separated_cells
from pdr_import.mapping import _digit_ink, align_slots, map_answers


class AnswerMappingTests(unittest.TestCase):
    def test_blank_answer_cell_does_not_inherit_neighbor_ocr_digit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            questions = root / "questions.json"
            ocr = root / "ocr.json"
            questions.write_text(json.dumps({
                "status": "unverified", "question_count": 2, "source_sha256": "questions",
                "questions": [
                    {"id": "1:1", "number": 1, "options": [{"number": 1}, {"number": 2}]},
                    {"id": "1:2", "number": 2, "options": [{"number": 1}, {"number": 2}]},
                ],
            }), encoding="utf-8")
            ocr.write_text(json.dumps({"source_sha256": "answers"}), encoding="utf-8")
            slots = [
                {"question_page": 1, "question_row": 0, "answer_page": 1, "answer_row": 1,
                 "column": number, "question_ocr": number, "answer_ocr": answer,
                 "question_ink": 100, "answer_ink": 100,
                 "question_digit_ink": 100, "answer_digit_ink": answer_ink}
                for number, answer, answer_ink in ((1, 2, 0), (2, 1, 100))
            ]
            with patch("pdr_import.mapping.read_slots", return_value=slots):
                result = map_answers(questions, ocr, root / "answers.pdf")
            self.assertIsNone(result["answers"][0]["candidate_option"])
            self.assertEqual(result["answers"][1]["candidate_option"], 1)

    def test_separated_question_ocr_assigns_nearby_digits_to_distinct_cells(self):
        image = np.full((120, 960), 255, dtype=np.uint8)
        lines = [[column * 120 for column in range(9)]] * 2
        tsv = ("text\tleft\ttop\twidth\theight\n"
               "161\t80\t12\t24\t30\n"
               "162\t280\t12\t24\t30\n"
               "169\t80\t116\t24\t30\n")
        with patch("pdr_import.answers.subprocess.run", return_value=SimpleNamespace(stdout=tsv.encode())), \
                patch("pdr_import.answers._tesseract_path", return_value="tesseract"):
            result = recognize_separated_cells(image, [0, 60, 120], lines, [0, 1])
        self.assertEqual(result[0][:2], [161, 162])
        self.assertEqual(result[1][0], 169)

    def test_exact_separated_numbers_prevent_end_of_section_shift(self):
        questions = [{"number": number} for number in range(161, 172)]
        slots = [
            {"column": column, "question_ocr": number, "question_ink": 150,
             "answer_ink": 100, "question_digit_ink": 150, "answer_digit_ink": 100}
            for column, number in enumerate(range(161, 169), start=1)
        ]
        slots += [
            {"column": column, "question_ocr": number, "question_ink": 150,
             "answer_ink": 100, "question_digit_ink": 150, "answer_digit_ink": 100}
            for column, number in enumerate(range(169, 172), start=1)
        ]
        slots += [
            {"column": column, "question_ocr": None, "question_ink": 0,
             "answer_ink": 0, "question_digit_ink": 0, "answer_digit_ink": 0}
            for column in range(4, 9)
        ]
        selected, skipped, _ = align_slots(questions, slots)
        self.assertEqual(selected, list(range(11)))
        self.assertEqual(skipped, list(range(11, 16)))

    def test_tracks_skewed_vertical_lines_per_row(self):
        image = np.full((108, 1100), 255, dtype=np.uint8)
        approximate = [20 + 120 * index for index in range(9)]
        for row, shift in enumerate((-10, 10)):
            for line in approximate:
                image[row * 54 + 4 : (row + 1) * 54 - 4, line + shift] = 0
        local = detect_local_vertical_lines(image, [0, 54, 108], approximate)
        self.assertEqual(local[0], [line - 10 for line in approximate])
        self.assertEqual(local[1], [line + 10 for line in approximate])

    def test_alignment_skips_blank_cell_between_questions(self):
        questions = [{"number": 1}, {"number": 2}]
        slots = [
            {"column": 1, "question_ocr": 1, "question_ink": 100, "answer_ink": 100},
            {"column": 2, "question_ocr": None, "question_ink": 0, "answer_ink": 0},
            {"column": 2, "question_ocr": 2, "question_ink": 100, "answer_ink": 100},
        ]
        selected, skipped, _ = align_slots(questions, slots)
        self.assertEqual(selected, [0, 2])
        self.assertEqual(skipped, [1])

    def test_digit_ink_ignores_left_side_grid_noise(self):
        image = np.full((60, 960), 255, dtype=np.uint8)
        vertical = [index * 120 for index in range(9)]
        image[10:45, 140:145] = 0  # Noise in the second cell, away from its digit.
        image[10:30, 205:215] = 0  # Printed digit near the second cell's right edge.
        scores = _digit_ink(image, [0, 60], vertical, 0)
        self.assertEqual(scores[0], 0)
        self.assertEqual(scores[1], 200)

    def test_alignment_prefers_printed_digits_over_dirty_blank_cells(self):
        questions = [{"number": 25}, {"number": 26}]
        slots = [
            {"column": 1, "question_ocr": None, "question_ink": 418, "answer_ink": 121,
             "question_digit_ink": 379, "answer_digit_ink": 121},
            {"column": 2, "question_ocr": 2526, "question_ink": 385, "answer_ink": 121,
             "question_digit_ink": 358, "answer_digit_ink": 93},
            {"column": 3, "question_ocr": None, "question_ink": 152, "answer_ink": 152,
             "question_digit_ink": 0, "answer_digit_ink": 0},
            {"column": 4, "question_ocr": None, "question_ink": 0, "answer_ink": 0,
             "question_digit_ink": 0, "answer_digit_ink": 0},
            {"column": 5, "question_ocr": None, "question_ink": 186, "answer_ink": 161,
             "question_digit_ink": 0, "answer_digit_ink": 0},
        ]
        selected, skipped, _ = align_slots(questions, slots)
        self.assertEqual(selected, [0, 1])
        self.assertEqual(skipped, [2, 3, 4])


if __name__ == "__main__":
    unittest.main()
