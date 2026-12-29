import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pdr_import.cli import CANDIDATE_REVISION, prepare_current_update
from pdr_import.review import UI_DIR


class RefreshTests(unittest.TestCase):
    def test_prepares_once_and_leaves_no_partial_update_on_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "sources"
            snapshot = source / "hsc-test"
            snapshot.mkdir(parents=True)
            (snapshot / "questions.pdf").write_bytes(b"questions")
            (snapshot / "answers.pdf").write_bytes(b"answers")
            manifest = {"version": "hsc-test", "pdfs": {"questions": {}, "answers": {}}}
            (snapshot / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            output = root / "updates"

            def questions(_pdf, candidate, images):
                self.assertTrue(images)
                candidate.mkdir()
                (candidate / "questions-candidate.json").write_text("{}", encoding="utf-8")
                return 0

            def answers(_pdf, candidate, _tesseract):
                (candidate / "answers-ocr-candidate.json").write_text("{}", encoding="utf-8")
                return 0

            def review(_questions, _mapping, _ocr, _pdf, destination):
                destination.mkdir()
                (destination / "review-data.json").write_text("{}", encoding="utf-8")
                for name in ("index.html", "review.js", "review.css"):
                    (destination / name).write_bytes((UI_DIR / name).read_bytes())

            with patch("pdr_import.cli.fetch_current_sources", return_value=manifest), \
                    patch("pdr_import.cli.import_questions", side_effect=questions) as extract, \
                    patch("pdr_import.cli.import_answers", side_effect=answers), \
                    patch("pdr_import.cli.map_answers", return_value={"answers": []}), \
                    patch("pdr_import.cli._add_visual_suggestions", side_effect=lambda _c, _p, m: m), \
                    patch("pdr_import.cli.build_review_workspace", side_effect=review):
                status, target = prepare_current_update(source, output, "https://hsc.gov.ua/test")
                self.assertEqual(status, "prepared")
                self.assertTrue((target / "review/review-data.json").is_file())
                status, _ = prepare_current_update(source, output, "https://hsc.gov.ua/test")
                self.assertEqual(status, "unchanged")
                (target / "review/review.js").write_text("stale UI", encoding="utf-8")
                status, _ = prepare_current_update(source, output, "https://hsc.gov.ua/test")
                self.assertEqual(status, "review-ui-updated")
                self.assertEqual((target / "review/review.js").read_bytes(), (UI_DIR / "review.js").read_bytes())
                self.assertEqual(extract.call_count, 1)
            self.assertEqual(json.loads((output / "latest-prepared.json").read_text(encoding="utf-8"))["version"], f"hsc-test-import{CANDIDATE_REVISION}")
            self.assertEqual(json.loads((target / "manifest.json").read_text(encoding="utf-8"))["source_version"], "hsc-test")

            next_snapshot = source / "hsc-next"
            next_snapshot.mkdir()
            (next_snapshot / "questions.pdf").write_bytes(b"new questions")
            (next_snapshot / "answers.pdf").write_bytes(b"new answers")
            next_manifest = {"version": "hsc-next", "pdfs": {"questions": {}, "answers": {}}}
            (next_snapshot / "manifest.json").write_text(json.dumps(next_manifest), encoding="utf-8")
            diff = {"status": "unverified_diff", "changed_question_count": 1}
            with patch("pdr_import.cli.fetch_current_sources", return_value=next_manifest), \
                    patch("pdr_import.cli.import_questions", side_effect=questions), \
                    patch("pdr_import.cli.import_answers", side_effect=answers), \
                    patch("pdr_import.cli.map_answers", return_value={"answers": []}), \
                    patch("pdr_import.cli._add_visual_suggestions", side_effect=lambda _c, _p, m: m), \
                    patch("pdr_import.cli.build_review_workspace", side_effect=review), \
                    patch("pdr_import.cli.compare_candidates", return_value=diff) as compare:
                status, target = prepare_current_update(source, output, "https://hsc.gov.ua/test")
            self.assertEqual(status, "prepared")
            self.assertEqual(json.loads((target / "changes.json").read_text(encoding="utf-8")), diff)
            self.assertEqual(json.loads((output / "latest-prepared.json").read_text(encoding="utf-8"))["version"], f"hsc-next-import{CANDIDATE_REVISION}")
            self.assertEqual(compare.call_count, 1)

            failed_root = root / "failed-updates"
            with patch("pdr_import.cli.fetch_current_sources", return_value=manifest), \
                    patch("pdr_import.cli.import_questions", return_value=1):
                with self.assertRaisesRegex(ValueError, "structural errors"):
                    prepare_current_update(source, failed_root, "https://hsc.gov.ua/test")
            self.assertFalse((failed_root / f"hsc-test-import{CANDIDATE_REVISION}").exists())

    def test_new_import_revision_rebuilds_unchanged_source_without_overwriting_previous_review(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "sources"
            snapshot = source / "hsc-test"
            snapshot.mkdir(parents=True)
            (snapshot / "questions.pdf").write_bytes(b"questions")
            (snapshot / "answers.pdf").write_bytes(b"answers")
            manifest = {"version": "hsc-test", "pdfs": {"questions": {}, "answers": {}}}
            (snapshot / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            output = root / "updates"
            old = output / "hsc-test-import1"
            (old / "candidate").mkdir(parents=True)
            (old / "review").mkdir()
            (old / "review" / "review-data.json").write_text("old review", encoding="utf-8")
            (output / "latest-prepared.json").write_text(json.dumps({"version": old.name}), encoding="utf-8")

            def questions(_pdf, candidate, images):
                self.assertTrue(images)
                candidate.mkdir()
                (candidate / "questions-candidate.json").write_text("{}", encoding="utf-8")
                return 0

            def answers(_pdf, candidate, _tesseract):
                (candidate / "answers-ocr-candidate.json").write_text("{}", encoding="utf-8")

            def review(_questions, _mapping, _ocr, _pdf, destination):
                destination.mkdir()
                (destination / "review-data.json").write_text("new review", encoding="utf-8")

            with patch("pdr_import.cli.fetch_current_sources", return_value=manifest), \
                    patch("pdr_import.cli.import_questions", side_effect=questions), \
                    patch("pdr_import.cli.import_answers", side_effect=answers), \
                    patch("pdr_import.cli.map_answers", return_value={"answers": []}), \
                    patch("pdr_import.cli._add_visual_suggestions", side_effect=lambda _c, _p, m: m), \
                    patch("pdr_import.cli.build_review_workspace", side_effect=review), \
                    patch("pdr_import.cli.compare_candidates", return_value={"changed_question_count": 1}):
                status, target = prepare_current_update(source, output, "https://hsc.gov.ua/test")
            self.assertEqual(status, "prepared")
            self.assertEqual(target.name, f"hsc-test-import{CANDIDATE_REVISION}")
            self.assertEqual((old / "review" / "review-data.json").read_text(encoding="utf-8"), "old review")
            self.assertEqual((target / "review" / "review-data.json").read_text(encoding="utf-8"), "new review")


if __name__ == "__main__":
    unittest.main()
