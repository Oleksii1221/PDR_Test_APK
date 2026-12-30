"""Carry human review to an unchanged answer scan and unchanged questions."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile


def _read_workspace(directory: Path) -> tuple[dict, dict[str, dict]]:
    data = json.loads((directory / "review-data.json").read_text(encoding="utf-8"))
    rows = data.get("questions")
    if (
        data.get("schema_version") != 1
        or data.get("status") != "unverified"
        or not isinstance(data.get("questions_sha256"), str)
        or not isinstance(data.get("answers_sha256"), str)
        or not isinstance(rows, list)
        or not rows
        or data.get("question_count") != len(rows)
    ):
        raise ValueError(f"Invalid review workspace: {directory}")
    by_id = {row["id"]: row for row in rows}
    if len(by_id) != len(rows):
        raise ValueError(f"Duplicate review IDs: {directory}")
    return data, by_id


def _image_hashes(directory: Path, row: dict) -> list[str]:
    hashes = []
    for relative in row.get("image_paths", []):
        path = Path(relative)
        if path.is_absolute() or len(path.parts) != 2 or path.parts[0] != "illustrations":
            raise ValueError(f"Unsafe illustration path: {relative}")
        source = (directory / path).resolve()
        if not source.is_relative_to(directory.resolve()) or not source.is_file():
            raise ValueError(f"Missing illustration: {relative}")
        hashes.append(hashlib.sha256(source.read_bytes()).hexdigest())
    return hashes


def carry_review(old_dir: Path, old_backup: Path, new_dir: Path, output: Path) -> dict:
    """Write an importable backup with only independently reusable reviews."""
    old_data, old_rows = _read_workspace(old_dir)
    new_data, new_rows = _read_workspace(new_dir)
    backup = json.loads(old_backup.read_text(encoding="utf-8"))
    if (
        backup.get("questions_sha256") != old_data["questions_sha256"]
        or backup.get("answers_sha256") != old_data["answers_sha256"]
        or (old_data.get("answer_mapping_sha256") is not None
            and backup.get("answer_mapping_sha256") != old_data["answer_mapping_sha256"])
        or not isinstance(backup.get("saved"), dict)
        or not isinstance(backup.get("reviewer", ""), str)
    ):
        raise ValueError("Old backup does not match the old review workspace")
    if old_data["answers_sha256"] != new_data["answers_sha256"]:
        raise ValueError("Answer PDF changed; answers must be checked against the new scan")
    if output.exists():
        raise FileExistsError(f"Review backup destination already exists: {output}")

    copied = {}
    for key, review in backup["saved"].items():
        old_row = old_rows.get(key)
        if (
            old_row is None
            or not isinstance(review, dict)
            or review.get("checked") is not True
            or not isinstance(review.get("reviewed_by"), str)
            or not review["reviewed_by"].strip()
            or review.get("source_page") != old_row["source_page"]
            or type(review.get("correct_option")) is not int
            or review["correct_option"] not in {option["number"] for option in old_row["options"]}
            or not isinstance(review.get("explanation", ""), str)
            or not isinstance(review.get("pdr_references", ""), str)
            or type(review.get("explanation_checked", False)) is not bool
            or (review.get("explanation_checked") is True and (
                not review.get("explanation", "").strip()
                or not review.get("pdr_references", "").strip()
                or not isinstance(review.get("explanation_reviewed_by"), str)
                or not review["explanation_reviewed_by"].strip()
            ))
        ):
            raise ValueError(f"Invalid old review: {key}")
        new_row = new_rows.get(key)
        if new_row is None:
            continue
        if (
            old_row["text"] != new_row["text"]
            or old_row["options"] != new_row["options"]
            or (
                old_row["source_page"], old_row["source_row"], old_row["source_column"]
            ) != (
                new_row["source_page"], new_row["source_row"], new_row["source_column"]
            )
            or _image_hashes(old_dir, old_row) != _image_hashes(new_dir, new_row)
        ):
            continue
        explanation_checked = (review.get("explanation_checked") is True
                               and old_data["questions_sha256"] == new_data["questions_sha256"])
        copied[key] = {
            "correct_option": review["correct_option"],
            "source_page": new_row["source_page"],
            "reviewed_by": review["reviewed_by"].strip(),
            "checked": True,
            "explanation": review.get("explanation", ""),
            "pdr_references": review.get("pdr_references", ""),
            "explanation_checked": explanation_checked,
            "explanation_reviewed_by": review["explanation_reviewed_by"].strip() if explanation_checked else "",
        }

    result = {
        "questions_sha256": new_data["questions_sha256"],
        "answers_sha256": new_data["answers_sha256"],
        "answer_mapping_sha256": new_data.get("answer_mapping_sha256"),
        "reviewer": backup.get("reviewer", ""),
        "saved": copied,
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
    return {"carried": len(copied), "old_reviewed": len(backup["saved"]), "new_questions": len(new_rows)}
