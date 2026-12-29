import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient

from pdr_web.accounts import create_user, reset_password, set_access
from pdr_web.app import create_app


class ExamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.dataset = root / "dataset.json"
        self.database = root / "attempts.sqlite3"
        records = [
            {
                "id": f"1:{number}",
                "section": "1",
                "number": number,
                "text": f"Synthetic test question {number}?",
                "options": [
                    {"number": 1, "text": "Right"},
                    {"number": 2, "text": "Wrong"},
                ],
                "image_paths": [],
                "correct_option": 1,
                "explanation": "Synthetic test explanation",
                "pdr_references": "1.1",
            }
            for number in range(1, 21)
        ]
        self.dataset.write_text(
            json.dumps({
                "schema_version": 1,
                "status": "reviewed_package",
                "dataset_version": "synthetic-test-only",
                "question_count": len(records),
                "questions": records,
            }),
            encoding="utf-8",
        )
        self.app = create_app(self.dataset, self.database, cookie_secure=False)
        self.client = TestClient(self.app)
        self.password = create_user(self.database, "student", days=30)
        response = self.client.post("/api/login", json={"username": "student", "password": self.password})
        self.assertEqual(response.status_code, 200)

    def _start(self):
        response = self.client.post("/api/exams")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_starts_twenty_questions_without_leaking_answers(self):
        exam = self._start()
        self.assertEqual(len(exam["questions"]), 20)
        self.assertEqual(exam["expires_at"] - exam["started_at"], 1200)
        self.assertNotIn("correct_option", json.dumps(exam["questions"]))
        self.assertNotIn("solutions", exam)
        self.assertEqual(self.client.get("/api/images/synthetic-test-only/dataset.json").status_code, 404)

    def test_completes_and_shows_review(self):
        exam = self._start()
        exam_id = exam["attempt_id"]
        for question in exam["questions"]:
            response = self.client.post(
                f"/api/exams/{exam_id}/answers",
                json={"question_id": question["id"], "option": 1},
            )
            self.assertEqual(response.status_code, 200)
            exam = response.json()
        self.assertEqual(exam["finish_reason"], "complete")
        self.assertTrue(exam["passed"])
        self.assertEqual(len(exam["solutions"]), 20)
        self.assertEqual(self.client.post(f"/api/exams/{exam_id}/answers", json={
            "question_id": exam["questions"][0]["id"], "option": 2,
        }).status_code, 409)

    def test_third_mistake_ends_exam(self):
        exam = self._start()
        exam_id = exam["attempt_id"]
        for question in exam["questions"][:3]:
            exam = self.client.post(
                f"/api/exams/{exam_id}/answers",
                json={"question_id": question["id"], "option": 2},
            ).json()
        self.assertEqual(exam["mistakes"], 3)
        self.assertEqual(exam["finish_reason"], "mistakes")
        self.assertFalse(exam["passed"])
        self.assertEqual(len(exam["solutions"]), 20)

    def test_timeout_is_enforced_on_server(self):
        exam = self._start()
        with closing(sqlite3.connect(self.database)) as connection:
            with connection:
                connection.execute("UPDATE attempts SET expires_at = 1 WHERE id = ?", (exam["attempt_id"],))
        response = self.client.post(
            f"/api/exams/{exam['attempt_id']}/answers",
            json={"question_id": exam["questions"][0]["id"], "option": 1},
        )
        self.assertEqual(response.status_code, 409)
        refreshed = self.client.get(f"/api/exams/{exam['attempt_id']}").json()
        self.assertEqual(refreshed["finish_reason"], "timeout")
        self.assertEqual(refreshed["answered_count"], 0)

    def test_rejects_unreviewed_dataset(self):
        package = json.loads(self.dataset.read_text(encoding="utf-8"))
        package["status"] = "unverified"
        self.dataset.write_text(json.dumps(package), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Only reviewed packages"):
            create_app(self.dataset, self.database)

    def test_requires_active_access_and_protects_images(self):
        visitor = TestClient(self.app)
        self.assertEqual(visitor.post("/api/exams").status_code, 401)
        self.assertEqual(visitor.get("/api/images/synthetic-test-only/example.webp").status_code, 401)
        self.assertFalse(visitor.get("/api/account").json()["authenticated"])
        set_access(self.database, "student", 0)
        self.assertEqual(self.client.post("/api/exams").status_code, 403)
        self.assertFalse(self.client.get("/api/account").json()["active"])

    def test_exam_belongs_to_account_and_revocation_takes_effect(self):
        exam = self._start()
        other_password = create_user(self.database, "other", days=30)
        other = TestClient(self.app)
        self.assertEqual(other.post("/api/login", json={
            "username": "other", "password": other_password,
        }).status_code, 200)
        self.assertEqual(other.get(f"/api/exams/{exam['attempt_id']}").status_code, 404)
        self.assertEqual(other.post(f"/api/exams/{exam['attempt_id']}/finish").status_code, 404)
        set_access(self.database, "student", 0)
        self.assertEqual(self.client.get(f"/api/exams/{exam['attempt_id']}").status_code, 403)

    def test_logout_ends_session(self):
        self.assertEqual(self.client.post("/api/logout").status_code, 200)
        self.assertEqual(self.client.post("/api/exams").status_code, 401)

    def test_password_reset_invalidates_session(self):
        new_password = reset_password(self.database, "student")
        self.assertEqual(self.client.post("/api/exams").status_code, 401)
        self.assertEqual(self.client.post("/api/login", json={
            "username": "student", "password": self.password,
        }).status_code, 401)
        self.assertEqual(self.client.post("/api/login", json={
            "username": "student", "password": new_password,
        }).status_code, 200)

    def test_rate_limits_repeated_wrong_passwords(self):
        visitor = TestClient(self.app)
        for _ in range(5):
            self.assertEqual(visitor.post("/api/login", json={
                "username": "student", "password": "wrong-password",
            }).status_code, 401)
        self.assertEqual(visitor.post("/api/login", json={
            "username": "student", "password": self.password,
        }).status_code, 429)

    def test_existing_attempt_table_gains_account_owner(self):
        old_database = self.dataset.parent / "old.sqlite3"
        with closing(sqlite3.connect(old_database)) as connection:
            connection.execute("""CREATE TABLE attempts (
                id TEXT PRIMARY KEY, dataset_version TEXT NOT NULL, started_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL, question_ids TEXT NOT NULL, answers TEXT NOT NULL,
                finished_at INTEGER, finish_reason TEXT
            )""")
        create_app(self.dataset, old_database, cookie_secure=False)
        with closing(sqlite3.connect(old_database)) as connection:
            names = {row[1] for row in connection.execute("PRAGMA table_info(attempts)")}
        self.assertIn("account_id", names)


if __name__ == "__main__":
    unittest.main()
