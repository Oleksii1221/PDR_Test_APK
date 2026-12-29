"""Timed 20-question exams backed by a reviewed official-source package."""

from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .accounts import (
    LoginBlocked, SESSION_SECONDS, connect as _connect, initialize_accounts,
    login, logout, session_user,
)
from .datasets import DatasetRegistry
from .exam_blueprint import TOPIC_COUNTS, available_categories, select_exam_questions


QUESTION_COUNT = 20
EXAM_SECONDS = 20 * 60
MAX_MISTAKES = 2
STATIC_DIR = Path(__file__).parent / "static"


class AnswerInput(BaseModel):
    question_id: str
    option: int


class LoginInput(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class ExamStartInput(BaseModel):
    category: str = Field(default="B", min_length=1, max_length=3)


def _initialize_database(path: Path) -> None:
    initialize_accounts(path)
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
                finish_reason TEXT,
                account_id INTEGER REFERENCES users(id),
                category TEXT NOT NULL DEFAULT 'B',
                option_orders TEXT NOT NULL DEFAULT '{}'
            )"""
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(attempts)")}
        if "account_id" not in columns:
            connection.execute("ALTER TABLE attempts ADD COLUMN account_id INTEGER REFERENCES users(id)")
        if "category" not in columns:
            connection.execute("ALTER TABLE attempts ADD COLUMN category TEXT NOT NULL DEFAULT 'B'")
        if "option_orders" not in columns:
            connection.execute("ALTER TABLE attempts ADD COLUMN option_orders TEXT NOT NULL DEFAULT '{}'")


def _option_orders(row: sqlite3.Row, questions: dict[str, dict[str, Any]]) -> dict[str, list[int]]:
    stored = json.loads(row["option_orders"])
    if not isinstance(stored, dict):
        raise HTTPException(409, "Stored answer order is invalid")
    result = {}
    for key in json.loads(row["question_ids"]):
        original = [option["number"] for option in questions[key]["options"]]
        order = stored.get(key, original)  # Attempts created before this feature keep their original order.
        if (not isinstance(order, list) or any(type(number) is not int for number in order)
                or sorted(order) != original):
            raise HTTPException(409, "Stored answer order is invalid")
        result[key] = order
    return result


def _public_question(record: dict[str, Any], version: str, order: list[int]) -> dict[str, Any]:
    by_number = {option["number"]: option for option in record["options"]}
    return {
        "id": record["id"],
        "section": record["section"],
        "number": record["number"],
        "text": record["text"],
        "options": [{"number": index, "text": by_number[number]["text"]}
                    for index, number in enumerate(order, start=1)],
        "image_urls": [
            f"/api/images/{version}/" + Path(path).name for path in record.get("image_paths", [])
        ],
    }


def _result(row: sqlite3.Row, questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    question_ids = json.loads(row["question_ids"])
    answers = json.loads(row["answers"])
    orders = _option_orders(row, questions)
    mistakes = sum(not item["correct"] for item in answers.values())
    result = {
        "attempt_id": row["id"],
        "dataset_version": row["dataset_version"],
        "category": row["category"],
        "started_at": row["started_at"],
        "expires_at": row["expires_at"],
        "finished_at": row["finished_at"],
        "finish_reason": row["finish_reason"],
        "answered_count": len(answers),
        "mistakes": mistakes,
        "passed": row["finished_at"] is not None and row["finish_reason"] == "complete" and mistakes <= MAX_MISTAKES,
        "questions": [_public_question(questions[key], row["dataset_version"], orders[key])
                      for key in question_ids],
        "answers": answers,
    }
    if row["finished_at"] is not None:
        result["solutions"] = {
            key: {
                "correct_option": orders[key].index(questions[key]["correct_option"]) + 1,
                "explanation": questions[key]["explanation"],
                "pdr_references": questions[key]["pdr_references"],
            }
            for key in question_ids
        }
    return result


def create_app(dataset_path: Path, database_path: Path, cookie_secure: bool = True) -> FastAPI:
    dataset_path = Path(dataset_path).resolve()
    database_path = Path(database_path).resolve()
    registry = DatasetRegistry(dataset_path)
    _initialize_database(database_path)
    app = FastAPI(title="Практика ПДР", docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    def require_access(request: Request) -> dict:
        user = session_user(database_path, request.cookies.get("pdr_session"))
        if user is None:
            raise HTTPException(401, "Sign in to continue")
        if user["access_until"] <= int(time.time()):
            raise HTTPException(403, "Subscription has expired")
        return user

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/info")
    def info() -> dict[str, Any]:
        version, questions = registry.current()
        return {
            "dataset_version": version,
            "question_pool": len(questions),
            "exam_questions": QUESTION_COUNT,
            "exam_seconds": EXAM_SECONDS,
            "max_mistakes": MAX_MISTAKES,
            "topic_counts": TOPIC_COUNTS,
            "categories": available_categories(questions),
        }

    @app.get("/api/account")
    def account(request: Request) -> dict[str, Any]:
        user = session_user(database_path, request.cookies.get("pdr_session"))
        if user is None:
            return {"authenticated": False, "active": False}
        return {"authenticated": True, "active": user["access_until"] > int(time.time()),
                "username": user["username"], "access_until": user["access_until"]}

    @app.post("/api/login")
    def sign_in(item: LoginInput, request: Request, response: Response) -> dict[str, Any]:
        try:
            result = login(database_path, item.username, item.password,
                           request.client.host if request.client else "unknown")
        except LoginBlocked as error:
            raise HTTPException(429, "Too many sign-in attempts; try again later") from error
        if result is None:
            raise HTTPException(401, "Invalid login or password")
        token, user = result
        response.set_cookie("pdr_session", token, max_age=SESSION_SECONDS, httponly=True,
                            secure=cookie_secure, samesite="lax", path="/")
        return {"authenticated": True, "active": user["access_until"] > int(time.time()),
                "username": user["username"], "access_until": user["access_until"]}

    @app.post("/api/logout")
    def sign_out(request: Request, response: Response) -> dict[str, bool]:
        logout(database_path, request.cookies.get("pdr_session"))
        response.delete_cookie("pdr_session", path="/", secure=cookie_secure, httponly=True, samesite="lax")
        return {"authenticated": False, "active": False}

    @app.get("/api/images/{version}/{filename}")
    def image(version: str, filename: str, user: dict = Depends(require_access)) -> FileResponse:
        if filename != Path(filename).name or not filename.endswith(".webp"):
            raise HTTPException(404)
        try:
            _, folder = registry.get(version)
        except KeyError as error:
            raise HTTPException(404) from error
        path = folder / "illustrations" / filename
        if not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="image/webp")

    @app.post("/api/exams")
    def start_exam(item: ExamStartInput | None = None, user: dict = Depends(require_access)) -> dict[str, Any]:
        version, questions = registry.current()
        category = item.category.upper() if item else "B"
        try:
            selected = select_exam_questions(questions, category)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        now = int(time.time())
        random = secrets.SystemRandom()
        option_orders = {
            key: random.sample([option["number"] for option in questions[key]["options"]],
                               len(questions[key]["options"]))
            for key in selected
        }
        attempt_id = secrets.token_urlsafe(32)
        with _connect(database_path) as connection:
            connection.execute(
                """INSERT INTO attempts (id, dataset_version, started_at, expires_at,
                    question_ids, answers, finished_at, finish_reason, account_id, category, option_orders)
                    VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)""",
                (attempt_id, version, now, now + EXAM_SECONDS, json.dumps(selected), "{}", user["id"],
                 category, json.dumps(option_orders)),
            )
            row = connection.execute("SELECT * FROM attempts WHERE id = ?", (attempt_id,)).fetchone()
        return _result(row, questions)

    def find_attempt(connection: sqlite3.Connection, attempt_id: str, account_id: int) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM attempts WHERE id = ? AND account_id = ?", (attempt_id, account_id)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Exam not found")
        return row

    def questions_for(row: sqlite3.Row) -> dict[str, dict[str, Any]]:
        try:
            questions, _ = registry.get(row["dataset_version"])
            return questions
        except KeyError as error:
            raise HTTPException(409, "Exam dataset is unavailable") from error

    def finish_if_expired(connection: sqlite3.Connection, row: sqlite3.Row, account_id: int) -> sqlite3.Row:
        if row["finished_at"] is None and int(time.time()) >= row["expires_at"]:
            connection.execute(
                "UPDATE attempts SET finished_at = ?, finish_reason = 'timeout' WHERE id = ?",
                (row["expires_at"], row["id"]),
            )
            return find_attempt(connection, row["id"], account_id)
        return row

    @app.get("/api/exams/{attempt_id}")
    def get_exam(attempt_id: str, user: dict = Depends(require_access)) -> dict[str, Any]:
        with _connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = finish_if_expired(connection, find_attempt(connection, attempt_id, user["id"]), user["id"])
            return _result(row, questions_for(row))

    @app.post("/api/exams/{attempt_id}/answers")
    def answer_exam(attempt_id: str, item: AnswerInput, user: dict = Depends(require_access)) -> dict[str, Any]:
        with _connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = finish_if_expired(connection, find_attempt(connection, attempt_id, user["id"]), user["id"])
            questions = questions_for(row)
            orders = _option_orders(row, questions)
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
            if not 1 <= item.option <= len(orders[item.question_id]):
                raise HTTPException(400, "Invalid option")
            correct_option = orders[item.question_id].index(question["correct_option"]) + 1
            correct = item.option == correct_option
            answers[item.question_id] = {
                "selected_option": item.option,
                "correct": correct,
                "correct_option": correct_option,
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
            row = find_attempt(connection, attempt_id, user["id"])
            return _result(row, questions)

    @app.post("/api/exams/{attempt_id}/finish")
    def finish_exam(attempt_id: str, user: dict = Depends(require_access)) -> dict[str, Any]:
        with _connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = finish_if_expired(connection, find_attempt(connection, attempt_id, user["id"]), user["id"])
            questions = questions_for(row)
            if row["finished_at"] is None:
                connection.execute(
                    "UPDATE attempts SET finished_at = ?, finish_reason = 'stopped' WHERE id = ?",
                    (int(time.time()), attempt_id),
                )
                row = find_attempt(connection, attempt_id, user["id"])
            return _result(row, questions)

    return app


def from_environment() -> FastAPI:
    dataset = os.environ.get("PDR_DATASET_PATH")
    if not dataset:
        raise RuntimeError("Set PDR_DATASET_PATH to a reviewed dataset.json or catalog.json")
    database = os.environ.get("PDR_DATABASE_PATH", "data/exams.sqlite3")
    secure = os.environ.get("PDR_COOKIE_SECURE", "1") != "0"
    return create_app(Path(dataset), Path(database), cookie_secure=secure)


app = from_environment() if os.environ.get("PDR_DATASET_PATH") else None
