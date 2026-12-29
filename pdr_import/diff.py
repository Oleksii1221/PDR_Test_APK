"""Compare two unverified source extractions before answer review."""

from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path


def _read_candidate(directory: Path) -> tuple[dict, dict[str, dict], dict[str, dict]]:
    questions = json.loads((directory / "questions-candidate.json").read_text(encoding="utf-8"))
    mapping = json.loads((directory / "answers-mapped-candidate.json").read_text(encoding="utf-8"))
    if questions.get("schema_version") != 1 or questions.get("status") != "unverified":
        raise ValueError(f"Invalid question candidate: {directory}")
    if mapping.get("schema_version") != 1 or mapping.get("status") != "unverified":
        raise ValueError(f"Invalid answer mapping: {directory}")
    rows = questions.get("questions")
    answers = mapping.get("answers")
    if not isinstance(rows, list) or not isinstance(answers, list):
        raise ValueError(f"Missing candidate records: {directory}")
    if questions.get("question_count") != len(rows) or mapping.get("question_count") != len(answers):
        raise ValueError(f"Candidate count differs from records: {directory}")
    by_id = {item["id"]: item for item in rows}
    mapped = {item["id"]: item for item in answers}
    if len(by_id) != len(rows) or len(mapped) != len(answers) or set(by_id) != set(mapped):
        raise ValueError(f"Duplicate or unmatched candidate IDs: {directory}")
    if mapping.get("questions_sha256") != questions.get("source_sha256"):
        raise ValueError(f"Question and answer mapping sources differ: {directory}")
    return {"questions_pdf": questions["source_sha256"], "answers_pdf": mapping["answers_sha256"]}, by_id, mapped


def _image_hashes(directory: Path, record: dict) -> list[str]:
    hashes = []
    for relative in record.get("image_paths", []):
        path = Path(relative)
        if path.is_absolute() or len(path.parts) != 2 or path.parts[0] != "illustrations":
            raise ValueError(f"Unsafe illustration path: {relative}")
        source = (directory / path).resolve()
        if not source.is_relative_to(directory.resolve()) or not source.is_file():
            raise ValueError(f"Missing illustration: {relative}")
        hashes.append(hashlib.sha256(source.read_bytes()).hexdigest())
    return hashes


def compare_candidates(old_dir: Path, new_dir: Path) -> dict:
    """Report changed IDs and fields without promoting OCR digits to answers."""
    old_source, old_questions, old_answers = _read_candidate(old_dir)
    new_source, new_questions, new_answers = _read_candidate(new_dir)
    changes = []
    counts: Counter[str] = Counter()
    order = list(new_questions) + [key for key in old_questions if key not in new_questions]
    for key in order:
        before = old_questions.get(key)
        after = new_questions.get(key)
        kinds = []
        if before is None:
            kinds.append("added")
        elif after is None:
            kinds.append("removed")
        else:
            if before["text"] != after["text"]:
                kinds.append("text_changed")
            if before["options"] != after["options"]:
                kinds.append("options_changed")
            if _image_hashes(old_dir, before) != _image_hashes(new_dir, after):
                kinds.append("illustrations_changed")
            if old_answers[key]["candidate_option"] != new_answers[key]["candidate_option"]:
                kinds.append("ocr_answer_changed")
            before_cell = tuple(old_answers[key].get(field) for field in ("source_page", "source_row", "source_column"))
            after_cell = tuple(new_answers[key].get(field) for field in ("source_page", "source_row", "source_column"))
            if before_cell != after_cell:
                kinds.append("answer_cell_changed")
        if kinds:
            counts.update(kinds)
            changes.append({
                "id": key,
                "kinds": kinds,
                "old_text": before["text"] if before else None,
                "new_text": after["text"] if after else None,
                "old_options": before["options"] if before else None,
                "new_options": after["options"] if after else None,
                "old_ocr_answer": old_answers[key]["candidate_option"] if before else None,
                "new_ocr_answer": new_answers[key]["candidate_option"] if after else None,
                "old_answer_cell": {field: old_answers[key].get(field) for field in ("source_page", "source_row", "source_column")} if before else None,
                "new_answer_cell": {field: new_answers[key].get(field) for field in ("source_page", "source_row", "source_column")} if after else None,
            })
    return {
        "schema_version": 1,
        "status": "unverified_diff",
        "old_source_sha256": old_source,
        "new_source_sha256": new_source,
        "question_pdf_changed": old_source["questions_pdf"] != new_source["questions_pdf"],
        "answer_pdf_changed": old_source["answers_pdf"] != new_source["answers_pdf"],
        "requires_full_answer_review": old_source["answers_pdf"] != new_source["answers_pdf"],
        "requires_answer_review_ids": [change["id"] for change in changes if "removed" not in change["kinds"]],
        "old_question_count": len(old_questions),
        "new_question_count": len(new_questions),
        "changed_question_count": len(changes),
        "counts_by_kind": dict(counts),
        "changes": changes,
    }
