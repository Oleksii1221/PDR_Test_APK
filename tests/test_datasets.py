import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from pdr_web.accounts import create_user
from pdr_web.app import create_app
from pdr_web.datasets import activate_package, select_version


def write_package(path: Path, version: str, correct_option: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [{
        "id": f"1:{number}", "section": "1", "number": number,
        "text": f"Synthetic {version} question {number}",
        "options": [{"number": 1, "text": "One"}, {"number": 2, "text": "Two"}],
        "image_paths": [], "correct_option": correct_option,
        "explanation": f"Synthetic explanation {version}", "pdr_references": "test",
    } for number in range(1, 21)]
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

            self.assertEqual(activate_package(catalog, second), "synthetic-b")
            self.assertEqual(client.get("/api/info").json()["dataset_version"], "synthetic-b")
            self.assertEqual(client.get(old_image).status_code, 200)
            new = client.post("/api/exams").json()
            self.assertEqual(new["dataset_version"], "synthetic-b")
            old_answer = client.post(f"/api/exams/{old['attempt_id']}/answers", json={
                "question_id": old["questions"][0]["id"], "option": 1,
            }).json()
            new_answer = client.post(f"/api/exams/{new['attempt_id']}/answers", json={
                "question_id": new["questions"][0]["id"], "option": 2,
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


if __name__ == "__main__":
    unittest.main()
