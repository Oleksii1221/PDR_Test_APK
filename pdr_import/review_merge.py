"""Combine source-matched review backups without inventing confirmations."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from .review_carry import _read_workspace


EXPLANATION_FIELDS = ("explanation", "pdr_references", "explanation_checked", "explanation_reviewed_by")


def _validate_review(key: str, review: dict, row: dict) -> None:
    if not isinstance(review, dict):
        raise ValueError(f"Invalid review: {key}")
    if review.get("checked") is True:
        if (type(review.get("correct_option")) is not int
                or review["correct_option"] not in {option["number"] for option in row["options"]}
                or review.get("source_page") != row["source_page"]
                or not isinstance(review.get("reviewed_by"), str)
                or not review["reviewed_by"].strip()):
            raise ValueError(f"Invalid scan confirmation: {key}")
    elif review.get("checked") not in (None, False):
        raise ValueError(f"Invalid scan confirmation: {key}")
    if (not isinstance(review.get("explanation", ""), str)
            or not isinstance(review.get("pdr_references", ""), str)
            or type(review.get("explanation_checked", False)) is not bool):
        raise ValueError(f"Invalid explanation: {key}")
    if review.get("explanation_checked") is True and (
            review.get("checked") is not True
            or not review.get("explanation", "").strip()
            or not review.get("pdr_references", "").strip()
            or not isinstance(review.get("explanation_reviewed_by"), str)
            or not review["explanation_reviewed_by"].strip()):
        raise ValueError(f"Invalid explanation confirmation: {key}")


def _merge_row(key: str, old: dict, new: dict) -> tuple[dict, bool]:
    if old.get("checked") and new.get("checked") and (
            old["correct_option"], old["source_page"]
    ) != (new["correct_option"], new["source_page"]):
        raise ValueError(f"Conflicting reviewed answers: {key}")
    answer = old if old.get("checked") else new
    old_explanation = (old.get("explanation", "").strip(), old.get("pdr_references", "").strip())
    new_explanation = (new.get("explanation", "").strip(), new.get("pdr_references", "").strip())
    superseded = False
    if old_explanation == new_explanation:
        explanation = old if old.get("explanation_checked") or not new.get("explanation_checked") else new
    elif old.get("explanation_checked") and not new.get("explanation_checked"):
        explanation = old
        superseded = bool(new_explanation[0] or new_explanation[1])
    elif new.get("explanation_checked") and not old.get("explanation_checked"):
        explanation = new
        superseded = bool(old_explanation[0] or old_explanation[1])
    elif not old_explanation[0] and not old_explanation[1]:
        explanation = new
    elif not new_explanation[0] and not new_explanation[1]:
        explanation = old
    else:
        raise ValueError(f"Conflicting explanation drafts: {key}")
    merged = dict(answer)
    for field in EXPLANATION_FIELDS:
        if field in explanation:
            merged[field] = explanation[field]
        else:
            merged.pop(field, None)
    return merged, superseded


def merge_review_backups(review_dir: Path, backups: list[Path], output: Path) -> dict:
    """Write one importable backup, preserving only explicit scan and explanation approvals."""
    if len(backups) < 2:
        raise ValueError("At least two review backups are required")
    if output.exists():
        raise FileExistsError(f"Review backup destination already exists: {output}")
    workspace, rows = _read_workspace(review_dir)
    identity = (workspace["questions_sha256"], workspace["answers_sha256"],
                workspace["answer_mapping_sha256"])
    merged: dict[str, dict] = {}
    superseded_drafts = 0
    for path in backups:
        backup = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(backup, dict)
                or tuple(backup.get(field) for field in (
                    "questions_sha256", "answers_sha256", "answer_mapping_sha256")) != identity
                or not isinstance(backup.get("saved"), dict)):
            raise ValueError(f"Review backup does not match workspace: {path}")
        for key, review in backup["saved"].items():
            if key not in rows:
                raise ValueError(f"Unknown review ID: {key}")
            _validate_review(key, review, rows[key])
            if key in merged:
                merged[key], superseded = _merge_row(key, merged[key], review)
                superseded_drafts += int(superseded)
            else:
                merged[key] = dict(review)
    result = {
        "questions_sha256": identity[0],
        "answers_sha256": identity[1],
        "answer_mapping_sha256": identity[2],
        "reviewer": "",
        "saved": {key: merged[key] for key in rows if key in merged},
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "reviewed_answers": sum(row.get("checked") is True for row in merged.values()),
        "reviewed_explanations": sum(row.get("explanation_checked") is True for row in merged.values()),
        "superseded_unapproved_drafts": superseded_drafts,
        "question_count": len(rows),
    }
