import json
from collections import Counter
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from pdr_web.accounts import create_user
from pdr_web.app import create_app
from pdr_web.datasets import activate_package, select_version


def write_package(path: Path, version: str, correct_option: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    numbers: Counter[str] = Counter()
    records = []
    for index, section in enumerate(["1"] * 10 + ["35"] * 4 + ["45"] * 4 + ["37"] * 2, start=1):
        numbers[section] += 1
        number = numbers[section]
        records.append({
            "id": f"{section}:{number}", "section": section, "number": number,
            "text": f"Synthetic {version} question {index}",
            "options": [{"number": 1, "text": "One"}, {"number": 2, "text": "Two"}],
            "image_paths": [], "correct_option": correct_option,
            "answer_reviewed_by": "synthetic-test",
            "explanation": f"Synthetic explanation {version}", "pdr_references": "test",
            "explanation_reviewed_by": "synthetic-test",
        })
    path.write_text(json.dumps({
        "schema_version": 1, "status": "reviewed_package", "dataset_version": version,
        "question_count": len(records), "questions": records,
    }), encoding="utf-8")


class DatasetActivationTests(unittest.TestCase):
    def test_switch_preserves_older_attempts_across_restart_and_rollback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "source-a/dataset.json"
            second = root / "source-b/dataset.json"
            catalog = root / "served/catalog.json"
            database = root / "attempts.sqlite3"
            write_package(first, "synthetic-a", 1)
            write_package(second, "synthetic-b", 2)
            (first.parent / "illustrations").mkdir()
            (first.parent / "illustrations/first.webp").write_bytes(b"synthetic-image")
            data = json.loads(first.read_text(encoding="utf-8"))
            data["questions"][0]["image_paths"] = ["illustrations/first.webp"]
            first.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(activate_package(catalog, first), "synthetic-a")
            app = create_app(catalog, database, cookie_secure=False)
            client = TestClient(app)
            password = create_user(database, "student", days=1)
            self.assertEqual(client.post("/api/login", json={
                "username": "student", "password": password,
            }).status_code, 200)
            old = client.post("/api/exams").json()
            self.assertEqual(old["dataset_version"], "synthetic-a")
            old_image = next(url for row in old["questions"] for url in row["image_urls"])
            old_option = next(option["number"] for option in old["questions"][0]["options"]
                              if option["text"] == "One")

            self.assertEqual(activate_package(catalog, second), "synthetic-b")
            self.assertEqual(client.get("/api/info").json()["dataset_version"], "synthetic-b")
            self.assertEqual(client.get(old_image).status_code, 200)
            new = client.post("/api/exams").json()
            self.assertEqual(new["dataset_version"], "synthetic-b")
            new_option = next(option["number"] for option in new["questions"][0]["options"]
                              if option["text"] == "Two")
            old_answer = client.post(f"/api/exams/{old['attempt_id']}/answers", json={
                "question_id": old["questions"][0]["id"], "option": old_option,
            }).json()
            new_answer = client.post(f"/api/exams/{new['attempt_id']}/answers", json={
                "question_id": new["questions"][0]["id"], "option": new_option,
            }).json()
            self.assertTrue(old_answer["answers"][old["questions"][0]["id"]]["correct"])
            self.assertTrue(new_answer["answers"][new["questions"][0]["id"]]["correct"])

            restarted = TestClient(create_app(catalog, database, cookie_secure=False))
            restarted.post("/api/login", json={"username": "student", "password": password})
            restored = restarted.get(f"/api/exams/{old['attempt_id']}").json()
            self.assertEqual(restored["dataset_version"], "synthetic-a")
            self.assertEqual(restored["answered_count"], 1)
            select_version(catalog, "synthetic-a")
            self.assertEqual(restarted.get("/api/info").json()["dataset_version"], "synthetic-a")

    def test_rejects_unverified_package_without_changing_catalog(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "unverified/dataset.json"
            catalog = root / "served/catalog.json"
            write_package(package, "synthetic-a", 1)
            data = json.loads(package.read_text(encoding="utf-8"))
            data["status"] = "unverified"
            package.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Only reviewed packages"):
                activate_package(catalog, package)
            self.assertFalse(catalog.exists())

    def test_rejects_missing_explanation_review_without_changing_catalog(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "incoming/dataset.json"
            catalog = root / "served/catalog.json"
            write_package(package, "synthetic-a", 1)
            data = json.loads(package.read_text(encoding="utf-8"))
            data["questions"][0].pop("explanation_reviewed_by")
            package.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid reviewed question"):
                activate_package(catalog, package)
            self.assertFalse(catalog.exists())

    def test_unfamiliar_section_cannot_be_activated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "incoming/dataset.json"
            catalog = root / "served/catalog.json"
            write_package(package, "synthetic-a", 1)
            data = json.loads(package.read_text(encoding="utf-8"))
            data["questions"][0]["section"] = "64"
            data["questions"][0]["id"] = "64:1"
            package.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unknown HSC section"):
                activate_package(catalog, package)
            self.assertFalse(catalog.exists())


if __name__ == "__main__":
    unittest.main()
