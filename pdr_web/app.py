"""Timed 20-question exams backed by a reviewed official-source package."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel


QUESTION_COUNT = 20
EXAM_SECONDS = 20 * 60
MAX_MISTAKES = 2
STATIC_DIR = Path(__file__).parent / "static"


class AnswerInput(BaseModel):
    question_id: str
    option: int


def _load_dataset(path: Path) -> tuple[dict[str, dict[str, Any]], str]:
    package = json.loads(path.read_text(encoding="utf-8"))
    if package.get("schema_version") != 1 or package.get("status") != "reviewed_package":
        raise ValueError("Only reviewed packages can power exams")
    records = package.get("questions")
    if not isinstance(records, list) or package.get("question_count") != len(records):
        raise ValueError("Invalid package question count")
    by_id: dict[str, dict[str, Any]] = {}
    for record in records:
        key = record["id"]
        choices = record["options"]
        if (
            key in by_id
            or key != f"{record['section']}:{record['number']}"
            or not record["text"].strip()
            or [item["number"] for item in choices] != list(range(1, len(choices) + 1))
            or record["correct_option"] not in {item["number"] for item in choices}
            or not record["explanation"].strip()
            or not record["pdr_references"].strip()
        ):
            raise ValueError(f"Invalid reviewed question {key}")
        by_id[key] = record
    if len(by_id) < QUESTION_COUNT:
        raise ValueError(f"At least {QUESTION_COUNT} reviewed questions are needed")
    return by_id, package["dataset_version"]


@contextmanager
def _connect(path: Path):
    connection = sqlite3.connect(path, timeout=15)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _initialize_database(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _connect(path) as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS attempts (
                id TEXT PRIMARY KEY,
                dataset_version TEXT NOT NULL,
                started_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                question_ids TEXT NOT NULL,
                answers TEXT NOT NULL,
                finished_at INTEGER,
                finish_reason TEXT
            )"""
        )


def _public_question(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "section": record["section"],
        "number": record["number"],
        "text": record["text"],
        "options": record["options"],
        "image_urls": [
            "/api/images/" + Path(path).name for path in record.get("image_paths", [])
        ],
    }


def _result(row: sqlite3.Row, questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    question_ids = json.loads(row["question_ids"])
    answers = json.loads(row["answers"])
    mistakes = sum(not item["correct"] for item in answers.values())
    result = {
        "attempt_id": row["id"],
        "dataset_version": row["dataset_version"],
        "started_at": row["started_at"],
        "expires_at": row["expires_at"],
        "finished_at": row["finished_at"],
        "finish_reason": row["finish_reason"],
        "answered_count": len(answers),
        "mistakes": mistakes,
        "passed": row["finished_at"] is not None and row["finish_reason"] == "complete" and mistakes <= MAX_MISTAKES,
        "questions": [_public_question(questions[key]) for key in question_ids],
        "answers": answers,
    }
    if row["finished_at"] is not None:
        result["solutions"] = {
            key: {
                "correct_option": questions[key]["correct_option"],
                "explanation": questions[key]["explanation"],
                "pdr_references": questions[key]["pdr_references"],
            }
            for key in question_ids
        }
    return result


def create_app(dataset_path: Path, database_path: Path) -> FastAPI:
    dataset_path = Path(dataset_path).resolve()
    database_path = Path(database_path).resolve()
    questions, version = _load_dataset(dataset_path)
    _initialize_database(database_path)
    app = FastAPI(title="Практика ПДР", docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/info")
    def info() -> dict[str, Any]:
        return {
            "dataset_version": version,
            "question_pool": len(questions),
            "exam_questions": QUESTION_COUNT,
            "exam_seconds": EXAM_SECONDS,
            "max_mistakes": MAX_MISTAKES,
        }

    @app.get("/api/images/{filename}")
    def image(filename: str) -> FileResponse:
        if filename != Path(filename).name or not filename.endswith(".webp"):
            raise HTTPException(404)
        path = dataset_path.parent / "illustrations" / filename
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="image/webp")

    @app.post("/api/exams")
    def start_exam() -> dict[str, Any]:
        selected = secrets.SystemRandom().sample(list(questions), QUESTION_COUNT)
        now = int(time.time())
        attempt_id = secrets.token_urlsafe(32)
        with _connect(database_path) as connection:
            connection.execute(
                "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                (attempt_id, version, now, now + EXAM_SECONDS, json.dumps(selected), "{}"),
            )
            row = connection.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        return _result(row, questions)

    def find_attempt(connection: sqlite3.Connection, attempt_id: str) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Exam not found")
        if row["dataset_version"] != version:
            raise HTTPException(409, "This exam uses an older dataset")
        return row

    def finish_if_expired(connection: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row:
        if row["finished_at"] is None and int(time.time()) >= row["expires_at"]:
            connection.execute(
                "UPDATE attempts SET finished_at = ?, finish_reason = 'timeout' WHERE id = ?",
                (row["expires_at"], row["id"]),
            )
            return find_attempt(connection, row["id"])
        return row

    @app.get("/api/exams/{attempt_id}")
    def get_exam(attempt_id: str) -> dict[str, Any]:
        with _connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = finish_if_expired(connection, find_attempt(connection, attempt_id))
            return _result(row, questions)

    @app.post("/api/exams/{attempt_id}/answers")
    def answer_exam(attempt_id: str, item: AnswerInput) -> dict[str, Any]:
        with _connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = finish_if_expired(connection, find_attempt(connection, attempt_id))
            if row["finished_at"] is not None:
                # Preserve the timeout transition before returning a conflict.
                connection.commit()
                raise HTTPException(409, "Exam already finished")
            question_ids = json.loads(row["question_ids"])
            answers = json.loads(row["answers"])
            if item.question_id not in question_ids:
                raise HTTPException(400, "Question is not in this exam")
            if item.question_id in answers:
                raise HTTPException(409, "Question already answered")
            question = questions[item.question_id]
            if item.option not in {choice["number"] for choice in question["options"]}:
                raise HTTPException(400, "Invalid option")
            correct = item.option == question["correct_option"]
            answers[item.question_id] = {
                "selected_option": item.option,
                "correct": correct,
                "correct_option": question["correct_option"],
                "explanation": question["explanation"],
                "pdr_references": question["pdr_references"],
            }
            mistakes = sum(not answer["correct"] for answer in answers.values())
            reason = "mistakes" if mistakes > MAX_MISTAKES else "complete" if len(answers) == QUESTION_COUNT else None
            finished_at = int(time.time()) if reason else None
            connection.execute(
                "UPDATE attempts SET answers = ?, finished_at = ?, finish_reason = ? WHERE id = ?",
                (json.dumps(answers, ensure_ascii=False), finished_at, reason, attempt_id),
            )
            row = find_attempt(connection, attempt_id)
            return _result(row, questions)

    @app.post("/api/exams/{attempt_id}/finish")
    def finish_exam(attempt_id: str) -> dict[str, Any]:
        with _connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = finish_if_expired(connection, find_attempt(connection, attempt_id))
            if row["finished_at"] is None:
                connection.execute(
                    "UPDATE attempts SET finished_at = ?, finish_reason = 'stopped' WHERE id = ?",
                    (int(time.time()), attempt_id),
                )
                row = find_attempt(connection, attempt_id)
            return _result(row, questions)

    return app


def from_environment() -> FastAPI:
    dataset = os.environ.get("PDR_DATASET_PATH")
    if not dataset:
        raise RuntimeError("Set PDR_DATASET_PATH to a reviewed package dataset.json")
    database = os.environ.get("PDR_DATABASE_PATH", "data/exams.sqlite3")
    return create_app(Path(dataset), Path(database))


app = from_environment() if os.environ.get("PDR_DATASET_PATH") else None
