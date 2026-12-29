from collections import Counter
import unittest

from pdr_web.exam_blueprint import (
    available_categories, pools_for_category, section_topic, select_exam_questions,
)


def sample_questions() -> dict:
    counts = {1: 12, 35: 5, 37: 3, 41: 4, 45: 4, 49: 4, 57: 5}
    return {
        f"{section}:{number}": {"section": str(section)}
        for section, amount in counts.items() for number in range(1, amount + 1)
    }


class ExamBlueprintTests(unittest.TestCase):
    def test_category_vehicle_pool_and_topic_quota(self):
        questions = sample_questions()
        self.assertEqual(available_categories(questions),
                         ["A1", "A", "B1", "B", "C1", "C", "BE", "C1E", "CE", "D1E", "DE"])
        for category, vehicle_section in (("A", "41"), ("B", "45"), ("C", "49"), ("CE", "57")):
            selected = select_exam_questions(questions, category)
            self.assertEqual(len(selected), 20)
            self.assertEqual(len(set(selected)), 20)
            self.assertEqual(Counter(section_topic(questions[key]["section"])[0] for key in selected),
                             {"rules": 10, "safety": 4, "vehicle": 4, "first_aid": 2})
            vehicles = {questions[key]["section"] for key in selected
                        if section_topic(questions[key]["section"])[0] == "vehicle"}
            self.assertEqual(vehicles, {vehicle_section})

    def test_unfamiliar_section_or_missing_topic_stops_selection(self):
        questions = sample_questions()
        with self.assertRaisesRegex(ValueError, "Not enough reviewed questions"):
            select_exam_questions(questions, "D")
        questions["64:1"] = {"section": "64"}
        with self.assertRaisesRegex(ValueError, "Unknown HSC section"):
            available_categories(questions)


if __name__ == "__main__":
    unittest.main()
