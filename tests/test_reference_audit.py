import json
from pathlib import Path
import tempfile
import unittest

from pdr_import.reference_audit import compare_reference_answers


class ReferenceAuditTests(unittest.TestCase):
    def test_sections_and_disagreements_are_diagnostic_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            mapping = root / "mapping.json"
            reference = root / "reference.json"
            mapping.write_text(json.dumps({
                "schema_version": 1, "status": "unverified", "question_count": 3,
                "questions_sha256": "questions", "answers_sha256": "answers",
                "answers": [
                    {"id": "1:1", "question_page": 1, "question_row": 0,
                     "source_page": 1, "source_row": 1, "source_column": 1,
                     "candidate_option": 2},
                    {"id": "33:152", "question_page": 1, "question_row": 0,
                     "source_page": 2, "source_row": 2, "source_column": 3,
                     "candidate_option": None, "visual_candidate_option": 1},
                    {"id": "2:1", "question_page": 1, "question_row": 0,
                     "source_page": 2, "source_row": 4, "source_column": 3,
                     "candidate_option": None, "visual_candidate_option": None},
                ],
            }), encoding="utf-8")
            reference.write_text(json.dumps({"questions": [
                {"section": "1", "number": 1, "correctNumber": 2},
                {"section": "33.3", "number": 152, "correctNumber": 3},
                {"section": "2", "number": 1, "correctNumber": 1},
            ]}), encoding="utf-8")
            result = compare_reference_answers(mapping, reference)
            self.assertEqual(result["status"], "diagnostic_only")
            self.assertEqual(result["ocr_same_count"], 1)
            self.assertEqual([item["id"] for item in result["visual_disagreements"]], ["33:152"])
            self.assertEqual([item["id"] for item in result["no_hint"]], ["2:1"])

            data = json.loads(reference.read_text(encoding="utf-8"))
            data["questions"].pop()
            reference.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "does not cover exactly"):
                compare_reference_answers(mapping, reference)


if __name__ == "__main__":
    unittest.main()
