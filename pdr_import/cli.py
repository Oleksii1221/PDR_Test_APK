"""Command line entry point for creating reviewable PDF import candidates."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import asdict
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

import pypdfium2 as pdfium

from .answers import extract_answer_tables
from .diff import compare_candidates
from .explanation_csv import export_explanation_csv, merge_explanation_csv
from .fetch import SOURCE_PAGE, fetch_current_sources, snapshot_local_sources
from .mapping import map_answers
from .package import build_package
from .questions import Question, extract_questions
from .reference_audit import compare_reference_answers
from .review import UI_DIR, build_review_workspace
from .review_carry import carry_review
from .review_merge import merge_review_backups
from .visual_digits import suggest_visual_digits


CANDIDATE_REVISION = 7


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _check_questions(questions: list[Question]) -> list[str]:
    errors: list[str] = []
    counts = Counter(question.id for question in questions)
    for key, count in counts.items():
        if count != 1:
            errors.append(f"Duplicate question ID {key}: {count}")
    for question in questions:
        if not question.text.strip():
            errors.append(f"Empty question text: {question.id}")
        if not 2 <= len(question.options) <= 8:
            errors.append(f"Unexpected option count: {question.id}: {len(question.options)}")
        actual = [option.number for option in question.options]
        expected = list(range(1, len(actual) + 1))
        if actual != expected:
            errors.append(f"Option sequence: {question.id}: {actual}")
        if any(not option.text.strip() for option in question.options):
            errors.append(f"Empty option text: {question.id}")
    return errors


def _export_illustrations(
    pdf_path: Path, questions: list[Question], output_dir: Path
) -> dict[str, list[str]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    by_page: dict[int, list[tuple[Question, list]]] = {}
    for question in questions:
        groups: dict[int, list] = {}
        for illustration in question.illustrations:
            groups.setdefault(illustration.page, []).append(illustration)
        for page, illustrations in groups.items():
            by_page.setdefault(page, []).append((question, illustrations))

    paths: dict[str, list[str]] = {}
    with closing(pdfium.PdfDocument(str(pdf_path))) as pdf:
        for page_number, entries in by_page.items():
            scale = 2
            rendered = pdf[page_number - 1].render(scale=scale).to_pil().convert("RGB")
            for question, illustrations in entries:
                box = (
                    max(0, int(min(item.x0 for item in illustrations) * scale) - 4),
                    max(0, int(min(item.top for item in illustrations) * scale) - 4),
                    min(rendered.width, int(max(item.x1 for item in illustrations) * scale) + 4),
                    min(rendered.height, int(max(item.bottom for item in illustrations) * scale) + 4),
                )
                if box[2] <= box[0] or box[3] <= box[1]:
                    raise ValueError(f"Invalid illustration box for {question.id}")
                filename = f"{question.section.replace('.', '_')}-{question.number}-p{page_number}.webp"
                rendered.crop(box).save(output_dir / filename, "WEBP", quality=88)
                paths.setdefault(question.id, []).append(f"illustrations/{filename}")
    return paths


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def import_questions(pdf_path: Path, output_dir: Path, images: bool) -> int:
    questions = extract_questions(pdf_path)
    errors = _check_questions(questions)
    image_paths = (
        _export_illustrations(pdf_path, questions, output_dir / "illustrations")
        if images and not errors
        else {}
    )
    records = []
    for question in questions:
        record = asdict(question)
        record["id"] = question.id
        record["image_paths"] = image_paths.get(question.id, [])
        records.append(record)
    _write_json(
        output_dir / "questions-candidate.json",
        {
            "schema_version": 1,
            "status": "unverified",
            "source_sha256": _sha256(pdf_path),
            "question_count": len(questions),
            "questions": records,
        },
    )
    _write_json(
        output_dir / "questions-report.json",
        {
            "question_count": len(questions),
            "section_count": len({question.section for question in questions}),
            "questions_with_images": sum(bool(question.illustrations) for question in questions),
            "errors": errors,
        },
    )
    print(f"Extracted {len(questions)} questions; validation errors: {len(errors)}")
    return 1 if errors else 0


def import_answers(pdf_path: Path, output_dir: Path, tesseract: str | None) -> int:
    tables = extract_answer_tables(pdf_path, tesseract)
    _write_json(
        output_dir / "answers-ocr-candidate.json",
        {
            "schema_version": 1,
            "status": "unverified",
            "source_sha256": _sha256(pdf_path),
            "pages": [asdict(table) for table in tables],
        },
    )
    filled = sum(value is not None for table in tables for row in table.rows for value in row)
    print(f"OCR read {len(tables)} pages and {filled} numeric cells; review required")
    return 0


def _write_mapping(mapping: dict, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(output_dir / "answers-mapped-candidate.json", mapping)
    with (output_dir / "answers-review-worksheet.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([
            "id", "candidate_option", "visual_candidate_option", "visual_neighbors_agree",
            "visual_crosscheck_option", "visual_crosscheck_neighbors_agree",
            "source_page", "source_row", "source_column", "flags",
        ])
        for item in mapping["answers"]:
            writer.writerow(
                [item["id"], item["candidate_option"] or "", item.get("visual_candidate_option") or "",
                 item.get("visual_neighbors_agree", 0), item.get("visual_crosscheck_option") or "",
                 item.get("visual_crosscheck_neighbors_agree", 0), item["source_page"],
                 item["source_row"], item["source_column"], ";".join(item["flags"])]
            )


def _add_visual_suggestions(candidate_dir: Path, answers_pdf: Path, mapping: dict) -> dict:
    questions = json.loads((candidate_dir / "questions-candidate.json").read_text(encoding="utf-8"))
    ocr = json.loads((candidate_dir / "answers-ocr-candidate.json").read_text(encoding="utf-8"))
    return suggest_visual_digits(answers_pdf, ocr, questions, mapping)


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _sync_review_ui(review_dir: Path) -> bool:
    """Refresh only static review controls; keep extracted scans and browser storage intact."""
    updated = False
    for name in ("index.html", "review.js", "review.css"):
        source = (UI_DIR / name).read_bytes()
        destination = review_dir / name
        if destination.is_file() and destination.read_bytes() == source:
            continue
        with tempfile.NamedTemporaryFile(dir=review_dir, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(source)
        try:
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        updated = True
    return updated


def prepare_current_update(
    sources_dir: Path, output_root: Path, page_url: str, tesseract: str | None = None,
    local_questions: Path | None = None, local_answers: Path | None = None,
) -> tuple[str, Path]:
    """Fetch and prepare a complete review candidate, never an approved dataset."""
    if (local_questions is None) != (local_answers is None):
        raise ValueError("Supply both local question and answer PDFs")
    manifest = (
        snapshot_local_sources(sources_dir, local_questions, local_answers)
        if local_questions is not None and local_answers is not None
        else fetch_current_sources(sources_dir, page_url)
    )
    source_version = manifest["version"]
    version = f"{source_version}-import{CANDIDATE_REVISION}"
    prepared_manifest = {
        **manifest, "version": version, "source_version": source_version,
        "pipeline_revision": CANDIDATE_REVISION,
    }
    snapshot = sources_dir / source_version
    target = output_root / version
    pointer_path = output_root / "latest-prepared.json"
    previous_version = None
    if pointer_path.is_file():
        previous_version = json.loads(pointer_path.read_text(encoding="utf-8"))["version"]
        if not isinstance(previous_version, str) or previous_version in {".", ".."} or Path(previous_version).name != previous_version:
            raise ValueError("Invalid previous prepared version")
    if target.exists():
        if all((target / path).is_file() for path in (
            "manifest.json", "candidate/questions-candidate.json",
            "candidate/answers-mapped-candidate.json", "review/review-data.json",
        )) and json.loads((target / "manifest.json").read_text(encoding="utf-8")) == prepared_manifest:
            updated_ui = _sync_review_ui(target / "review")
            if previous_version != version:
                _write_json_atomic(pointer_path, {"version": version})
            return "review-ui-updated" if updated_ui else "unchanged", target
        raise FileExistsError(f"Incomplete update destination already exists: {target}")
    output_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pdr-update-", dir=output_root) as temporary:
        staging = Path(temporary) / version
        staging.mkdir()
        candidate = staging / "candidate"
        questions_pdf = snapshot / "questions.pdf"
        answers_pdf = snapshot / "answers.pdf"
        if import_questions(questions_pdf, candidate, images=True):
            raise ValueError("Question extraction has structural errors")
        import_answers(answers_pdf, candidate, tesseract)
        mapping = map_answers(
            candidate / "questions-candidate.json",
            candidate / "answers-ocr-candidate.json",
            answers_pdf,
            tesseract,
        )
        mapping = _add_visual_suggestions(candidate, answers_pdf, mapping)
        _write_mapping(mapping, candidate)
        if previous_version and previous_version != version:
            previous = output_root / previous_version / "candidate"
            if not previous.is_dir():
                raise ValueError(f"Previous prepared candidate is missing: {previous}")
            _write_json(staging / "changes.json", compare_candidates(previous, candidate))
        build_review_workspace(
            candidate / "questions-candidate.json",
            candidate / "answers-mapped-candidate.json",
            candidate / "answers-ocr-candidate.json",
            answers_pdf,
            staging / "review",
        )
        _write_json(staging / "manifest.json", prepared_manifest)
        staging.rename(target)
    _write_json_atomic(pointer_path, {"version": version})
    return "prepared", target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    question_parser = subparsers.add_parser("questions", help="Extract question PDF")
    question_parser.add_argument("pdf", type=Path)
    question_parser.add_argument("--out", type=Path, default=Path("build/import"))
    question_parser.add_argument("--images", action="store_true")
    answer_parser = subparsers.add_parser("answers", help="OCR scanned answer PDF")
    answer_parser.add_argument("pdf", type=Path)
    answer_parser.add_argument("--out", type=Path, default=Path("build/import"))
    answer_parser.add_argument("--tesseract")
    fetch_parser = subparsers.add_parser("fetch", help="Download current official source PDFs")
    fetch_parser.add_argument("--out", type=Path, default=Path("sources/official"))
    fetch_parser.add_argument("--page-url", default=SOURCE_PAGE)
    package_parser = subparsers.add_parser("package", help="Build dataset from an answer-cell-matched review backup")
    package_parser.add_argument("--candidate", type=Path, required=True)
    package_parser.add_argument("--mapping", type=Path, required=True)
    package_parser.add_argument("--questions-pdf", type=Path, required=True)
    package_parser.add_argument("--answers-pdf", type=Path, required=True)
    package_parser.add_argument("--review-backup", type=Path, required=True)
    package_parser.add_argument("--ids-file", type=Path, help="JSON array of reviewed IDs for a small sample package")
    package_parser.add_argument("--out", type=Path, required=True)
    map_parser = subparsers.add_parser("map-answers", help="Map scanned answer cells to question IDs for review")
    map_parser.add_argument("--questions", type=Path, required=True)
    map_parser.add_argument("--ocr", type=Path, required=True)
    map_parser.add_argument("--answers-pdf", type=Path, required=True)
    map_parser.add_argument("--tesseract")
    map_parser.add_argument("--out", type=Path, default=Path("build/import"))
    review_parser = subparsers.add_parser("review", help="Build a local answer and explanation review page")
    review_parser.add_argument("--questions", type=Path, required=True)
    review_parser.add_argument("--mapping", type=Path, required=True)
    review_parser.add_argument("--ocr", type=Path, required=True)
    review_parser.add_argument("--answers-pdf", type=Path, required=True)
    review_parser.add_argument("--out", type=Path, required=True)
    carry_parser = subparsers.add_parser("carry-review", help="Reuse reviewed rows unchanged in a new source version")
    carry_parser.add_argument("--old-review", type=Path, required=True)
    carry_parser.add_argument("--old-backup", type=Path, required=True)
    carry_parser.add_argument("--new-review", type=Path, required=True)
    carry_parser.add_argument("--out", type=Path, required=True)
    merge_reviews_parser = subparsers.add_parser(
        "merge-reviews", help="Combine source-matched answer and explanation reviews"
    )
    merge_reviews_parser.add_argument("--review", type=Path, required=True)
    merge_reviews_parser.add_argument("--backups", type=Path, nargs="+", required=True)
    merge_reviews_parser.add_argument("--out", type=Path, required=True)
    export_explanations_parser = subparsers.add_parser(
        "export-explanations", help="Export a version-bound CSV of all explanation drafts"
    )
    export_explanations_parser.add_argument("--review", type=Path, required=True)
    export_explanations_parser.add_argument("--backup", type=Path, required=True)
    export_explanations_parser.add_argument("--out", type=Path, required=True)
    export_explanations_parser.add_argument(
        "--pending-reviewed-only", action="store_true",
        help="Export only scan-reviewed questions lacking a checked explanation"
    )
    merge_explanations_parser = subparsers.add_parser(
        "merge-explanations", help="Merge explanation CSV into a matching review backup"
    )
    merge_explanations_parser.add_argument("--review", type=Path, required=True)
    merge_explanations_parser.add_argument("--backup", type=Path, required=True)
    merge_explanations_parser.add_argument("--csv", type=Path, required=True)
    merge_explanations_parser.add_argument("--out", type=Path, required=True)
    merge_explanations_parser.add_argument("--replace", action="store_true")
    refresh_parser = subparsers.add_parser("refresh", help="Fetch current PDFs and prepare a review workspace")
    refresh_parser.add_argument("--sources", type=Path, default=Path("sources/official"))
    refresh_parser.add_argument("--out", type=Path, default=Path("build/updates"))
    refresh_parser.add_argument("--page-url", default=SOURCE_PAGE)
    refresh_parser.add_argument("--tesseract")
    refresh_parser.add_argument("--local-questions", type=Path, help="Explicitly supplied question PDF; freshness unverified")
    refresh_parser.add_argument("--local-answers", type=Path, help="Explicitly supplied answer PDF; freshness unverified")
    diff_parser = subparsers.add_parser("diff", help="Compare two unverified question imports")
    diff_parser.add_argument("--old", type=Path, required=True, help="Previous candidate directory")
    diff_parser.add_argument("--new", type=Path, required=True, help="New candidate directory")
    diff_parser.add_argument("--out", type=Path, required=True, help="JSON change report")
    audit_parser = subparsers.add_parser("audit-reference", help="Compare an independent answer reading for review triage")
    audit_parser.add_argument("--mapping", type=Path, required=True)
    audit_parser.add_argument("--reference", type=Path, required=True)
    audit_parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command in {"questions", "answers"} and not args.pdf.is_file():
        parser.error(f"PDF not found: {args.pdf}")
    try:
        if args.command == "questions":
            return import_questions(args.pdf, args.out, args.images)
        if args.command == "answers":
            return import_answers(args.pdf, args.out, args.tesseract)
        if args.command == "package":
            package = build_package(
                args.candidate,
                args.mapping,
                args.questions_pdf,
                args.answers_pdf,
                args.review_backup,
                args.out,
                json.loads(args.ids_file.read_text(encoding="utf-8")) if args.ids_file else None,
            )
            print(f"Built reviewed package {package['dataset_version']} with {package['question_count']} questions")
            return 0
        if args.command == "map-answers":
            mapping = map_answers(args.questions, args.ocr, args.answers_pdf, args.tesseract)
            questions = json.loads(args.questions.read_text(encoding="utf-8"))
            ocr = json.loads(args.ocr.read_text(encoding="utf-8"))
            mapping = suggest_visual_digits(args.answers_pdf, ocr, questions, mapping)
            _write_mapping(mapping, args.out)
            print(
                f"Mapped {mapping['question_count']} questions; "
                f"{mapping['candidate_answer_count']} OCR and "
                f"{mapping['visual_suggestion_count']} visual suggestions; "
                f"{mapping['visual_ocr_disagreement_count']} OCR/shape disagreements and "
                f"{mapping['ocr_without_visible_glyph_count']} OCR cells without visible glyphs; "
                "all require review"
            )
            return 0
        if args.command == "review":
            result = build_review_workspace(
                args.questions, args.mapping, args.ocr, args.answers_pdf, args.out
            )
            print(f"Prepared local review page for {result['question_count']} questions at {args.out}")
            return 0
        if args.command == "carry-review":
            result = carry_review(args.old_review, args.old_backup, args.new_review, args.out)
            print(f"Carried {result['carried']} of {result['old_reviewed']} reviewed rows; backup at {args.out}")
            return 0
        if args.command == "merge-reviews":
            result = merge_review_backups(args.review, args.backups, args.out)
            print(
                f"Merged {result['reviewed_answers']}/{result['question_count']} scan-reviewed answers "
                f"and {result['reviewed_explanations']} reviewed explanations into {args.out}; "
                f"{result['superseded_unapproved_drafts']} unapproved drafts superseded"
            )
            return 0
        if args.command == "export-explanations":
            count = export_explanation_csv(args.review, args.backup, args.out,
                                           pending_reviewed_only=args.pending_reviewed_only)
            print(f"Exported {count} explanation rows to {args.out}")
            return 0
        if args.command == "merge-explanations":
            count = merge_explanation_csv(args.review, args.backup, args.csv, args.out,
                                          replace=args.replace)
            print(f"Merged {count} explanation drafts into {args.out}; answers unchanged")
            return 0
        if args.command == "refresh":
            status, target = prepare_current_update(
                args.sources, args.out, args.page_url, args.tesseract,
                args.local_questions, args.local_answers,
            )
            print(f"{status.capitalize()} unverified update at {target}")
            return 0
        if args.command == "diff":
            report = compare_candidates(args.old, args.new)
            _write_json(args.out, report)
            print(f"Changed {report['changed_question_count']} question IDs; report at {args.out}")
            return 0
        if args.command == "audit-reference":
            report = compare_reference_answers(args.mapping, args.reference)
            _write_json(args.out, report)
            print(
                f"Diagnostic only: {len(report['ocr_disagreements'])} OCR disagreements, "
                f"{len(report['visual_disagreements'])} visual disagreements, "
                f"{len(report['no_hint'])} without a hint; report at {args.out}"
            )
            return 0
        manifest = fetch_current_sources(args.out, args.page_url)
        print(f"Downloaded source snapshot {manifest['version']}")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Import failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
