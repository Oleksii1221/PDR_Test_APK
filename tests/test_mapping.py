import unittest

import numpy as np

from pdr_import.answers import detect_local_vertical_lines
from pdr_import.mapping import _digit_ink, align_slots


class AnswerMappingTests(unittest.TestCase):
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
