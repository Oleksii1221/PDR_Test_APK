"""Build a versioned site dataset from reviewed official-source material.

This module checks completeness and provenance of review files. It cannot
prove that a human transcribed the scanned answer PDF correctly.
"""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import pypdfium2 as pdfium

from .review import answer_mapping_sha256
from .known_issues import UNRESOLVED_ANSWER_IDS


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _assert_same_ids(label: str, expected: set[str], actual: set[str]) -> None:
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    if missing or unexpected:
        raise ValueError(
            f"{label} does not match questions: {len(missing)} missing, "
            f"{len(unexpected)} unexpected; examples: {missing[:3]} {unexpected[:3]}"
        )


def _source_image(candidate_dir: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or not path.parts or path.parts[0] != "illustrations":
        raise ValueError(f"Unexpected illustration path: {relative}")
    source = (candidate_dir / path).resolve()
    if not source.is_relative_to(candidate_dir.resolve()) or not source.is_file():
        raise ValueError(f"Missing or unsafe illustration: {relative}")
    return source


def build_package(
    candidate_json: Path,
    mapping_json: Path,
    questions_pdf: Path,
    answers_pdf: Path,
    review_backup_json: Path,
    output_dir: Path,
    selected_ids: list[str] | None = None,
) -> dict:
    """Validate all rows and create a complete local package atomically."""
    candidate = json.loads(candidate_json.read_text(encoding="utf-8"))
    if candidate.get("schema_version") != 1 or candidate.get("status") != "unverified":
        raise ValueError("Unsupported question candidate")
    if candidate.get("source_sha256") != _sha256(questions_pdf):
        raise ValueError("Question candidate does not match the supplied official PDF")
    questions = candidate.get("questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError("Question candidate is empty")
    by_id = {record["id"]: record for record in questions}
    if len(by_id) != len(questions) or candidate.get("question_count") != len(questions):
        raise ValueError("Question candidate has duplicate IDs or an incorrect count")

    mapping = json.loads(mapping_json.read_text(encoding="utf-8"))
    if (
        mapping.get("schema_version") != 1
        or mapping.get("status") != "unverified"
        or mapping.get("questions_sha256") != candidate["source_sha256"]
        or mapping.get("answers_sha256") != _sha256(answers_pdf)
        or not isinstance(mapping.get("answers"), list)
        or mapping.get("question_count") != len(questions)
        or [item["id"] for item in mapping["answers"]] != [item["id"] for item in questions]
    ):
        raise ValueError("Answer mapping does not match the supplied questions and PDFs")
    backup = json.loads(review_backup_json.read_text(encoding="utf-8"))
    if (
        backup.get("questions_sha256") != candidate["source_sha256"]
        or backup.get("answers_sha256") != mapping["answers_sha256"]
        or backup.get("answer_mapping_sha256") != answer_mapping_sha256(mapping)
        or not isinstance(backup.get("saved"), dict)
    ):
        raise ValueError("Review backup does not match the answer-cell mapping and PDFs")
    if selected_ids is None:
        _assert_same_ids("Reviewed answers and explanations", set(by_id), set(backup["saved"]))
        selected = set(by_id)
    else:
        if (not isinstance(selected_ids, list) or not selected_ids
                or any(not isinstance(key, str) for key in selected_ids)
                or len(set(selected_ids)) != len(selected_ids)):
            raise ValueError("Selected question IDs must be a nonempty list without duplicates")
        selected = set(selected_ids)
        _assert_same_ids("Selected questions", selected, selected & set(by_id))
        _assert_same_ids("Selected reviews", selected, selected & set(backup["saved"]))
        unexpected = set(backup["saved"]) - set(by_id)
        if unexpected:
            raise ValueError(f"Review backup has unknown question IDs: {sorted(unexpected)[:3]}")
    mapped_by_id = {item["id"]: item for item in mapping["answers"]}
    unresolved = selected & UNRESOLVED_ANSWER_IDS.get(
        (candidate["source_sha256"], mapping["answers_sha256"]), set()
    )
    if unresolved:
        raise ValueError(f"Unresolved answer issue blocks packaging: {sorted(unresolved)}")

    with closing(pdfium.PdfDocument(str(answers_pdf))) as answer_document:
        answer_page_count = len(answer_document)
    images: dict[str, Path] = {}
    records = []
    for question in questions:
        key = question["id"]
        if key not in selected:
            continue
        if key != f"{question['section']}:{question['number']}":
            raise ValueError(f"Question ID does not match section and number: {key}")
        review = backup["saved"][key]
        mapped = mapped_by_id[key]
        choices = question["options"]
        if (
            not choices
            or not question["text"].strip()
            or [option["number"] for option in choices] != list(range(1, len(choices) + 1))
            or any(not option["text"].strip() for option in choices)
        ):
            raise ValueError(f"Incomplete question {key}")
        if not isinstance(review, dict):
            raise ValueError(f"Invalid review for {key}")
        choice = review.get("correct_option")
        page = review.get("source_page")
        if type(choice) is not int or choice not in {option["number"] for option in choices}:
            raise ValueError(f"Answer outside available options for {key}")
        if type(page) is not int or page != mapped["source_page"] or not 1 <= page <= answer_page_count:
            raise ValueError(f"Answer source page differs from mapping or PDF for {key}")
        if review.get("checked") is not True or not isinstance(review.get("reviewed_by"), str) or not review["reviewed_by"].strip():
            raise ValueError(f"Missing scan confirmation or reviewer for {key}")
        if (not isinstance(review.get("explanation"), str) or not review["explanation"].strip()
                or not isinstance(review.get("pdr_references"), str) or not review["pdr_references"].strip()):
            raise ValueError(f"Missing explanation or PDR reference for {key}")
        if (review.get("explanation_checked") is not True
                or not isinstance(review.get("explanation_reviewed_by"), str)
                or not review["explanation_reviewed_by"].strip()):
            raise ValueError(f"Explanation has not been reviewed for {key}")
        for relative in question.get("image_paths", []):
            images[relative] = _source_image(candidate_json.parent, relative)
        records.append(
            {
                "id": key,
                "section": question["section"],
                "number": question["number"],
                "text": question["text"],
                "options": choices,
                "image_paths": question.get("image_paths", []),
                "correct_option": choice,
                "answer_source_page": page,
                "answer_reviewed_by": review["reviewed_by"].strip(),
                "explanation": review["explanation"].strip(),
                "pdr_references": review["pdr_references"].strip(),
                "explanation_reviewed_by": review["explanation_reviewed_by"].strip(),
            }
        )

    source_hashes = {
        "questions_pdf": _sha256(questions_pdf),
        "answers_pdf": _sha256(answers_pdf),
    }
    content_hash = hashlib.sha256(
        json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    version = (
        "hsc-" + source_hashes["questions_pdf"][:12] + "-"
        + source_hashes["answers_pdf"][:12] + "-" + content_hash[:12]
    )
    package = {
        "schema_version": 1,
        "status": "reviewed_package",
        "dataset_version": version,
        "source_sha256": source_hashes,
        "content_sha256": content_hash,
        "question_count": len(records),
        "questions": records,
    }
    if output_dir.exists():
        raise FileExistsError(f"Package destination already exists: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pdr-package-", dir=output_dir.parent) as temporary:
        staging = Path(temporary) / "package"
        staging.mkdir()
        for relative, source in images.items():
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        (staging / "dataset.json").write_text(
            json.dumps(package, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        staging.rename(output_dir)
    return package
