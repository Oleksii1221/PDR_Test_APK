"""Map scanned answer-table cells to question IDs for human review.

The mapping uses table order, visible cell ink, and OCR question numbers. It
does not verify the answer digits; every output remains an import candidate.
"""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium

from .answers import detect_grid, detect_local_vertical_lines, recognize_separated_cells


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ink(image: np.ndarray, horizontal: list[int], vertical: list[int], row: int) -> list[int]:
    scores: list[int] = []
    for column in range(8):
        crop = image[
            horizontal[row] + 8 : horizontal[row + 1] - 8,
            vertical[column] + 4 : vertical[column + 1] - 4,
        ]
        scores.append(int((crop < 200).sum()))
    return scores


def _digit_ink(image: np.ndarray, horizontal: list[int], vertical: list[int], row: int) -> list[int]:
    """Count ink near the right edge where table digits are printed, away from grid rules."""
    scores: list[int] = []
    for column in range(8):
        left, right = vertical[column], vertical[column + 1]
        crop = image[
            horizontal[row] + 8 : horizontal[row + 1] - 8,
            max(left + 6, right - 42) : right - 6,
        ]
        scores.append(int((crop < 200).sum()))
    return scores


def read_slots(answers_pdf: Path, ocr_candidate: dict, tesseract: str | Path | None = None) -> list[dict]:
    """Pair question/answer rows, including pairs split across PDF pages."""
    if ocr_candidate.get("status") != "unverified":
        raise ValueError("Expected raw unverified answer OCR")
    if ocr_candidate.get("source_sha256") != _sha256(answers_pdf):
        raise ValueError("Answer OCR does not match the supplied official PDF")
    pages = ocr_candidate.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("Answer OCR has no pages")
    rows: list[dict] = []
    with closing(pdfium.PdfDocument(str(answers_pdf))) as pdf:
        if len(pdf) != len(pages):
            raise ValueError("Answer PDF page count changed after OCR")
        for page_index, page in enumerate(pages):
            image = np.asarray(pdf[page_index].render(scale=300 / 72).to_pil().convert("L"))
            horizontal, vertical = detect_grid(image)
            local_lines = detect_local_vertical_lines(image, horizontal, vertical)
            if (
                page.get("page") != page_index + 1
                or page.get("horizontal_lines") != horizontal
                or page.get("vertical_lines") != vertical
                or page.get("local_vertical_lines") != local_lines
                or len(page.get("rows", [])) != len(horizontal) - 1
            ):
                raise ValueError(f"Answer grid changed on page {page_index + 1}; rerun OCR")
            question_rows = [index for index in range(len(page["rows"])) if (len(rows) + index) % 2 == 0]
            separated = recognize_separated_cells(image, horizontal, local_lines, question_rows, tesseract)
            for row_index, values in enumerate(page["rows"]):
                if len(values) != 8:
                    raise ValueError(f"Expected eight cells on page {page_index + 1}, row {row_index}")
                cell_values = list(values)
                if row_index in separated:
                    cell_values = [recognized if recognized is not None else original
                                   for recognized, original in zip(separated[row_index], cell_values)]
                rows.append(
                    {
                        "page": page_index + 1,
                        "row": row_index,
                        "ocr": cell_values,
                        "ink": _ink(image, horizontal, local_lines[row_index], row_index),
                        "digit_ink": _digit_ink(image, horizontal, local_lines[row_index], row_index),
                    }
                )
    if len(rows) % 2:
        raise ValueError("Unpaired question/answer table row")
    slots: list[dict] = []
    for question_row, answer_row in zip(rows[::2], rows[1::2]):
        for column in range(8):
            slots.append(
                {
                    "question_page": question_row["page"],
                    "question_row": question_row["row"],
                    "answer_page": answer_row["page"],
                    "answer_row": answer_row["row"],
                    "column": column + 1,
                    "question_ocr": question_row["ocr"][column],
                    "answer_ocr": answer_row["ocr"][column],
                    "question_ink": question_row["ink"][column],
                    "answer_ink": answer_row["ink"][column],
                    "question_digit_ink": question_row["digit_ink"][column],
                    "answer_digit_ink": answer_row["digit_ink"][column],
                }
            )
    return slots


def _skip_cost(slot: dict, maximum_number: int) -> float:
    ink = max(slot.get("question_digit_ink", slot["question_ink"]),
              slot.get("answer_digit_ink", slot["answer_ink"]))
    cost = 0 if ink < 25 else 1 if ink < 50 else 3 if ink < 100 else 8
    number = slot["question_ocr"]
    if number is not None and 1 <= number <= maximum_number:
        cost += 3
    return cost


def _match_cost(question: dict, slot: dict, maximum_number: int) -> float:
    question_ink = slot.get("question_digit_ink", slot["question_ink"])
    answer_ink = slot.get("answer_digit_ink", slot["answer_ink"])
    cost = (4 if question_ink < 25 else 1 if question_ink < 50 else 0)
    cost += 2 if answer_ink < 25 else 0.5 if answer_ink < 50 else 0
    number = slot["question_ocr"]
    if number == question["number"]:
        cost -= 4
    elif number is not None and 1 <= number <= maximum_number:
        cost += 1
    if question["number"] == 1 and slot["column"] != 1:
        cost += 15
    return cost


def align_slots(questions: list[dict], slots: list[dict]) -> tuple[list[int], list[int], float]:
    """Choose a monotonic one-cell-per-question alignment by minimum cost."""
    question_count, slot_count = len(questions), len(slots)
    if not questions or slot_count < question_count:
        raise ValueError("Answer table has fewer slots than extracted questions")
    maximum_number = max(question["number"] for question in questions)
    skipped_costs = np.array([_skip_cost(slot, maximum_number) for slot in slots], dtype=np.float32)
    back = np.zeros((question_count + 1, slot_count + 1), dtype=np.uint8)
    previous = np.full(slot_count + 1, np.inf, dtype=np.float32)
    previous[0] = 0
    for column in range(1, slot_count + 1):
        previous[column] = previous[column - 1] + skipped_costs[column - 1]
    for row, question in enumerate(questions, start=1):
        current = np.full(slot_count + 1, np.inf, dtype=np.float32)
        for column in range(row, slot_count - (question_count - row) + 1):
            match = previous[column - 1] + _match_cost(question, slots[column - 1], maximum_number)
            skip = current[column - 1] + skipped_costs[column - 1]
            if match <= skip:
                current[column] = match
                back[row, column] = 1
            else:
                current[column] = skip
        previous = current
    if not np.isfinite(previous[slot_count]):
        raise ValueError("Could not align all questions to the answer table")
    selected: list[int] = []
    skipped: list[int] = []
    row, column = question_count, slot_count
    while row or column:
        if back[row, column]:
            selected.append(column - 1)
            row -= 1
            column -= 1
        else:
            skipped.append(column - 1)
            column -= 1
    selected.reverse()
    skipped.reverse()
    return selected, skipped, float(previous[slot_count])


def map_answers(questions_json: Path, answers_ocr_json: Path, answers_pdf: Path,
                tesseract: str | Path | None = None) -> dict:
    questions_candidate = json.loads(questions_json.read_text(encoding="utf-8"))
    if questions_candidate.get("status") != "unverified":
        raise ValueError("Expected unverified question extraction candidate")
    questions = questions_candidate.get("questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError("Question candidate is empty")
    if questions_candidate.get("question_count") != len(questions):
        raise ValueError("Question candidate count differs from records")
    if len({question["id"] for question in questions}) != len(questions):
        raise ValueError("Duplicate question IDs")
    ocr_candidate = json.loads(answers_ocr_json.read_text(encoding="utf-8"))
    slots = read_slots(answers_pdf, ocr_candidate, tesseract)
    selected, skipped, cost = align_slots(questions, slots)
    mapped: list[dict] = []
    for question, slot_index in zip(questions, selected):
        slot = slots[slot_index]
        available = {option["number"] for option in question["options"]}
        candidate_option = (
            slot["answer_ocr"]
            if slot["answer_digit_ink"] > 0 and slot["answer_ocr"] in available
            else None
        )
        flags: list[str] = []
        if slot["question_ocr"] != question["number"]:
            flags.append("question_ocr_unconfirmed")
        if slot["question_ink"] < 25:
            flags.append("weak_question_ink")
        if slot["answer_ink"] < 25:
            flags.append("weak_answer_ink")
        if slot["question_digit_ink"] < 25:
            flags.append("weak_question_digit_ink")
        if slot["answer_digit_ink"] < 25:
            flags.append("weak_answer_digit_ink")
        if candidate_option is None:
            flags.append("answer_ocr_unconfirmed")
        mapped.append(
            {
                "id": question["id"],
                "candidate_option": candidate_option,
                "source_page": slot["answer_page"],
                "source_row": slot["answer_row"],
                "source_column": slot["column"],
                "question_page": slot["question_page"],
                "question_row": slot["question_row"],
                "question_ocr": slot["question_ocr"],
                "answer_ocr": slot["answer_ocr"],
                "question_ink": slot["question_ink"],
                "answer_ink": slot["answer_ink"],
                "question_digit_ink": slot["question_digit_ink"],
                "answer_digit_ink": slot["answer_digit_ink"],
                "flags": flags,
            }
        )
    return {
        "schema_version": 1,
        "status": "unverified",
        "questions_sha256": questions_candidate["source_sha256"],
        "answers_sha256": ocr_candidate["source_sha256"],
        "question_count": len(questions),
        "slot_count": len(slots),
        "alignment_cost": cost,
        "candidate_answer_count": sum(item["candidate_option"] is not None for item in mapped),
        "question_number_ocr_exact_count": sum(not any(flag == "question_ocr_unconfirmed" for flag in item["flags"]) for item in mapped),
        "assigned_weak_question_count": sum(slots[index]["question_digit_ink"] < 25 for index in selected),
        "skipped_inked_slot_count": sum(slots[index]["question_digit_ink"] > 100 for index in skipped),
        "skipped_slots": [slots[index] for index in skipped],
        "answers": mapped,
    }
