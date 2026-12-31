"""Exercise an imported package through the same HTTP API as the browser."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import tempfile

from fastapi.testclient import TestClient

from pdr_web.accounts import create_user
from pdr_web.app import create_app
from pdr_web.exam_blueprint import section_topic


EXPECTED_TOPICS = {"rules": 10, "safety": 4, "vehicle": 4, "first_aid": 2}


def verify_package(path: Path) -> dict:
    package = json.loads(path.read_text(encoding="utf-8"))
    by_id = {row["id"]: row for row in package["questions"]}
    with tempfile.TemporaryDirectory(prefix="pdr-package-check-") as temporary:
        database = Path(temporary) / "attempts.sqlite3"
        client = TestClient(create_app(path, database, cookie_secure=False))
        password = create_user(database, "package-check", days=1)
        login = client.post("/api/login", json={"username": "package-check", "password": password})
        if login.status_code != 200:
            raise AssertionError(f"Login failed: {login.status_code}")
        response = client.post("/api/exams", json={"category": "B"})
        if response.status_code != 200:
            raise AssertionError(f"Category B exam failed: {response.status_code} {response.text}")
        exam = response.json()
        if (len(exam["questions"]) != 20 or exam["expires_at"] - exam["started_at"] != 1200
                or "solutions" in exam):
            raise AssertionError("Expected 20 unanswered questions, a 20-minute timer, and no leaked solutions")
        topics = Counter(section_topic(row["section"])[0] for row in exam["questions"])
        if topics != EXPECTED_TOPICS:
            raise AssertionError(f"Wrong category B topic counts: {topics}")
        images = [url for row in exam["questions"] for url in row["image_urls"]]
        if not images or any(client.get(url).status_code != 200 for url in images):
            raise AssertionError("A question illustration is missing")
        if TestClient(create_app(path, Path(temporary) / "other.sqlite3", cookie_secure=False)).get(images[0]).status_code != 401:
            raise AssertionError("Unauthenticated users can load illustrations")

        for row in exam["questions"]:
            source = by_id[row["id"]]
            original = next(option["text"] for option in source["options"]
                            if option["number"] == source["correct_option"])
            displayed = [option["number"] for option in row["options"] if option["text"] == original]
            if len(displayed) != 1:
                raise AssertionError(f"Could not uniquely identify the displayed answer for {row['id']}")
            response = client.post(f"/api/exams/{exam['attempt_id']}/answers", json={
                "question_id": row["id"], "option": displayed[0],
            })
            if response.status_code != 200:
                raise AssertionError(f"Could not answer {row['id']}: {response.status_code}")
        finished = response.json()
        if (finished["finish_reason"] != "complete" or not finished["passed"]
                or finished["answered_count"] != 20 or len(finished.get("solutions", {})) != 20):
            raise AssertionError("The completed exam did not show all solutions")
        if any(not solution["explanation"].strip() or not solution["pdr_references"].strip()
               for solution in finished["solutions"].values()):
            raise AssertionError("A completed explanation or reference is empty")
        restored = client.get(f"/api/exams/{exam['attempt_id']}")
        if restored.status_code != 200 or restored.json()["solutions"] != finished["solutions"]:
            raise AssertionError("The finished exam did not survive a reload")
        return {"dataset_version": exam["dataset_version"], "questions": 20,
                "explanations": len(finished["solutions"]), "images_checked": len(images)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify_package(args.dataset.resolve()), ensure_ascii=False))


if __name__ == "__main__":
    main()
