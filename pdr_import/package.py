"""Build a versioned site dataset from reviewed official-source material.

This module checks completeness and provenance of review files. It cannot
prove that a human transcribed the scanned answer PDF correctly.
"""

from __future__ import annotations

import csv
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import pypdfium2 as pdfium


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_review_csv(path: Path, columns: set[str]) -> dict[str, dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or set(reader.fieldnames) != columns:
            raise ValueError(f"{path.name} must have columns: {', '.join(sorted(columns))}")
        result: dict[str, dict[str, str]] = {}
        for line, row in enumerate(reader, start=2):
            key = (row.get("id") or "").strip()
            if not key:
                raise ValueError(f"{path.name}:{line}: missing question id")
            if key in result:
                raise ValueError(f"{path.name}:{line}: duplicate question id {key}")
            result[key] = {name: (row.get(name) or "").strip() for name in columns}
    return result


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
    questions_pdf: Path,
    answers_pdf: Path,
    reviewed_answers_csv: Path,
    explanations_csv: Path,
    output_dir: Path,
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

    answers = _read_review_csv(
        reviewed_answers_csv, {"id", "correct_option", "source_page", "reviewed_by"}
    )
    explanations = _read_review_csv(
        explanations_csv, {"id", "explanation", "pdr_references"}
    )
    _assert_same_ids("Reviewed answers", set(by_id), set(answers))
    _assert_same_ids("Explanations", set(by_id), set(explanations))

    with closing(pdfium.PdfDocument(str(answers_pdf))) as answer_document:
        answer_page_count = len(answer_document)
    images: dict[str, Path] = {}
    records = []
    for question in questions:
        key = question["id"]
        if key != f"{question['section']}:{question['number']}":
            raise ValueError(f"Question ID does not match section and number: {key}")
        answer = answers[key]
        explanation = explanations[key]
        choices = question["options"]
        if (
            not choices
            or not question["text"].strip()
            or [option["number"] for option in choices] != list(range(1, len(choices) + 1))
            or any(not option["text"].strip() for option in choices)
        ):
            raise ValueError(f"Incomplete question {key}")
        try:
            choice = int(answer["correct_option"])
            page = int(answer["source_page"])
        except ValueError as error:
            raise ValueError(f"Invalid answer number or source page for {key}") from error
        if str(choice) != answer["correct_option"] or choice not in {
            option["number"] for option in choices
        }:
            raise ValueError(f"Answer outside available options for {key}")
        if not 1 <= page <= answer_page_count:
            raise ValueError(f"Answer source page outside PDF for {key}")
        if not answer["reviewed_by"]:
            raise ValueError(f"Missing answer reviewer for {key}")
        if not explanation["explanation"] or not explanation["pdr_references"]:
            raise ValueError(f"Missing explanation or PDR reference for {key}")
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
                "answer_reviewed_by": answer["reviewed_by"],
                "explanation": explanation["explanation"],
                "pdr_references": explanation["pdr_references"],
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
