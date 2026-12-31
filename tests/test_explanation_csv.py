import csv
import json
from pathlib import Path
import tempfile
import unittest

from pdr_import.explanation_csv import export_explanation_csv, merge_explanation_csv


class ExplanationCsvTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.review = self.root / "review"
        self.review.mkdir()
        self.workspace = {
            "schema_version": 1, "status": "unverified", "question_count": 1,
            "questions_sha256": "questions", "answers_sha256": "answers",
            "answer_mapping_sha256": "mapping", "questions": [{
                "id": "1:1", "text": "Що означає знак?",
                "options": [{"number": 1, "text": "Так"}, {"number": 2, "text": "Ні"}],
                "image_paths": [], "source_page": 1,
            }],
        }
        (self.review / "review-data.json").write_text(json.dumps(self.workspace), encoding="utf-8")
        self.backup = self.root / "backup.json"
        self.backup.write_text(json.dumps({
            "questions_sha256": "questions", "answers_sha256": "answers",
            "answer_mapping_sha256": "mapping", "reviewer": "Reviewer",
            "saved": {"1:1": {"correct_option": 2, "source_page": 1,
                              "reviewed_by": "Reviewer", "checked": True,
                              "explanation": "", "pdr_references": ""}},
        }), encoding="utf-8")

    def _edit_csv(self, path, explanation="Original explanation", references="30.3"):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        rows[0]["explanation"] = explanation
        rows[0]["pdr_references"] = references
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

    def test_exports_all_rows_and_merges_draft_without_changing_answer(self):
        csv_path = self.root / "explanations.csv"
        self.assertEqual(export_explanation_csv(self.review, self.backup, csv_path), 1)
        with csv_path.open(encoding="utf-8-sig", newline="") as stream:
            row = next(csv.DictReader(stream))
        self.assertEqual(row["correct_option"], "2")
        self.assertEqual(row["question"], "Що означає знак?")
        self._edit_csv(csv_path)
        output = self.root / "merged.json"
        self.assertEqual(merge_explanation_csv(self.review, self.backup, csv_path, output), 1)
        saved = json.loads(output.read_text(encoding="utf-8"))["saved"]["1:1"]
        self.assertEqual(saved["correct_option"], 2)
        self.assertIs(saved["checked"], True)
        self.assertEqual(saved["explanation"], "Original explanation")
        self.assertEqual(saved["pdr_references"], "30.3")

    def test_changed_question_rejects_old_csv_without_writing_backup(self):
        csv_path = self.root / "explanations.csv"
        export_explanation_csv(self.review, self.backup, csv_path)
        self._edit_csv(csv_path)
        self.workspace["questions"][0]["text"] = "Інше питання"
        (self.review / "review-data.json").write_text(json.dumps(self.workspace), encoding="utf-8")
        output = self.root / "merged.json"
        with self.assertRaisesRegex(ValueError, "Question changed"):
            merge_explanation_csv(self.review, self.backup, csv_path, output)
        self.assertFalse(output.exists())

    def test_stale_backup_and_partial_draft_are_rejected(self):
        csv_path = self.root / "explanations.csv"
        export_explanation_csv(self.review, self.backup, csv_path)
        self._edit_csv(csv_path, references="")
        with self.assertRaisesRegex(ValueError, "both be filled"):
            merge_explanation_csv(self.review, self.backup, csv_path, self.root / "merged.json")
        self.workspace["answer_mapping_sha256"] = "new-mapping"
        (self.review / "review-data.json").write_text(json.dumps(self.workspace), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "does not match"):
            export_explanation_csv(self.review, self.backup, self.root / "stale.csv")

    def test_changed_draft_clears_previous_explanation_approval(self):
        backup = json.loads(self.backup.read_text(encoding="utf-8"))
        old = backup["saved"]["1:1"]
        old.update({"explanation": "Old explanation", "pdr_references": "1.1",
                    "explanation_checked": True, "explanation_reviewed_by": "Editor"})
        self.backup.write_text(json.dumps(backup), encoding="utf-8")
        csv_path = self.root / "explanations.csv"
        export_explanation_csv(self.review, self.backup, csv_path)
        self._edit_csv(csv_path)
        output = self.root / "merged.json"
        self.assertEqual(merge_explanation_csv(self.review, self.backup, csv_path, output,
                                               replace=True), 1)
        changed = json.loads(output.read_text(encoding="utf-8"))["saved"]["1:1"]
        self.assertIs(changed["explanation_checked"], False)
        self.assertEqual(changed["explanation_reviewed_by"], "")

    def test_pending_export_excludes_unchecked_and_approved_rows(self):
        self.workspace["questions"].append({
            "id": "1:2", "text": "Інше питання?",
            "options": [{"number": 1, "text": "Так"}, {"number": 2, "text": "Ні"}],
            "image_paths": [], "source_page": 1,
        })
        self.workspace["question_count"] = 2
        (self.review / "review-data.json").write_text(json.dumps(self.workspace), encoding="utf-8")
        output = self.root / "pending.csv"
        self.assertEqual(export_explanation_csv(self.review, self.backup, output,
                                                pending_reviewed_only=True), 1)
        with output.open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual([row["id"] for row in csv.DictReader(stream)], ["1:1"])

        backup = json.loads(self.backup.read_text(encoding="utf-8"))
        backup["saved"]["1:1"].update({
            "explanation": "Reason", "pdr_references": "PDR 1.10",
            "explanation_checked": True, "explanation_reviewed_by": "Editor",
        })
        self.backup.write_text(json.dumps(backup), encoding="utf-8")
        self.assertEqual(export_explanation_csv(self.review, self.backup,
                                                self.root / "empty.csv",
                                                pending_reviewed_only=True), 0)


if __name__ == "__main__":
    unittest.main()
