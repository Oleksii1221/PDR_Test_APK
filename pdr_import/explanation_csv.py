"""Exchange original explanation drafts without changing reviewed answers."""

from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .review_carry import _image_hashes, _read_workspace


FIELDS = ("id", "question_sha256", "question", "options", "correct_option",
          "explanation", "pdr_references")


def _fingerprint(directory: Path, row: dict) -> str:
    content = {
        "text": row["text"],
        "options": row["options"],
        "images": _image_hashes(directory, row),
    }
    return hashlib.sha256(json.dumps(
        content, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()


def _backup(directory: Path, path: Path) -> tuple[dict, dict[str, dict]]:
    workspace, rows = _read_workspace(directory)
    backup = json.loads(path.read_text(encoding="utf-8"))
    if (backup.get("questions_sha256") != workspace["questions_sha256"]
            or backup.get("answers_sha256") != workspace["answers_sha256"]
            or backup.get("answer_mapping_sha256") != workspace.get("answer_mapping_sha256")
            or not isinstance(backup.get("saved"), dict)
            or not set(backup["saved"]).issubset(rows)):
        raise ValueError("Review backup does not match this workspace")
    return backup, rows


def export_explanation_csv(directory: Path, backup_path: Path, output: Path,
                           *, pending_reviewed_only: bool = False) -> int:
    """Write every question with its current draft and exact-content fingerprint."""
    backup, rows = _backup(directory, backup_path)
    if output.exists():
        raise FileExistsError(f"Explanation CSV already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8-sig", newline="", dir=output.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            count = 0
            for key, row in rows.items():
                review = backup["saved"].get(key, {})
                if pending_reviewed_only and (review.get("checked") is not True
                                              or review.get("explanation_checked") is True):
                    continue
                writer.writerow({
                    "id": key,
                    "question_sha256": _fingerprint(directory, row),
                    "question": row["text"],
                    "options": " | ".join(f"{option['number']}. {option['text']}" for option in row["options"]),
                    "correct_option": review.get("correct_option", "") if review.get("checked") else "",
                    "explanation": review.get("explanation", ""),
                    "pdr_references": review.get("pdr_references", ""),
                })
                count += 1
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return count


def merge_explanation_csv(directory: Path, backup_path: Path, csv_path: Path,
                          output: Path, *, replace: bool = False) -> int:
    """Add drafts to a version-matched backup; never set answer confirmation."""
    backup, rows = _backup(directory, backup_path)
    if output.exists():
        raise FileExistsError(f"Review backup already exists: {output}")
    seen: set[str] = set()
    added = 0
    with csv_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or not set(FIELDS).issubset(reader.fieldnames):
            raise ValueError("Explanation CSV has missing columns")
        for item in reader:
            key = item["id"]
            if key in seen or key not in rows:
                raise ValueError(f"Unknown or duplicate explanation ID: {key}")
            seen.add(key)
            if item["question_sha256"] != _fingerprint(directory, rows[key]):
                raise ValueError(f"Question changed since CSV export: {key}")
            explanation = (item["explanation"] or "").strip()
            references = (item["pdr_references"] or "").strip()
            if not explanation and not references:
                continue
            if not explanation or not references:
                raise ValueError(f"Explanation and references must both be filled: {key}")
            review = backup["saved"].setdefault(key, {})
            if not replace and (review.get("explanation") or review.get("pdr_references")) and (
                review.get("explanation") != explanation or review.get("pdr_references") != references
            ):
                raise ValueError(f"Existing explanation differs; use --replace to update: {key}")
            if review.get("explanation") != explanation or review.get("pdr_references") != references:
                review["explanation_checked"] = False
                review["explanation_reviewed_by"] = ""
            review["explanation"] = explanation
            review["pdr_references"] = references
            added += 1
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(backup, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return added
