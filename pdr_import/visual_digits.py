"""Offer unverified visual digit suggestions for answer cells missed by OCR."""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import hashlib
from pathlib import Path

import numpy as np
from PIL import Image
import pypdfium2 as pdfium


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _glyph(image: np.ndarray, page: dict, row: int, column: int) -> np.ndarray | None:
    horizontal = page["horizontal_lines"]
    local = page["local_vertical_lines"]
    if not 0 <= row < len(horizontal) - 1 or not 0 <= row < len(local) or not 1 <= column <= 8:
        raise ValueError("Answer cell is outside the scanned grid")
    lines = local[row]
    if len(lines) != 9:
        raise ValueError("Answer grid has an unexpected column count")
    x0, x1 = max(lines[column - 1] + 6, lines[column] - 42), lines[column] - 6
    y0, y1 = horizontal[row] + 6, horizontal[row + 1] - 6
    if not (0 <= x0 < x1 <= image.shape[1] and 0 <= y0 < y1 <= image.shape[0]):
        raise ValueError("Answer cell is outside the rendered PDF page")
    cell = image[y0:y1, x0:x1]
    points = np.where(cell < 170)
    if len(points[0]) < 8:
        return None
    top, bottom = max(0, int(points[0].min()) - 2), min(cell.shape[0], int(points[0].max()) + 3)
    left, right = max(0, int(points[1].min()) - 2), min(cell.shape[1], int(points[1].max()) + 3)
    glyph = Image.fromarray(cell[top:bottom, left:right]).resize((24, 32))
    return np.asarray(glyph, dtype=np.float32).reshape(-1) / 255


def suggest_visual_digits(
    answers_pdf: Path, ocr_candidate: dict, questions_candidate: dict, mapping: dict
) -> dict:
    """Add nearest-glyph suggestions without changing the OCR answer candidate."""
    if (
        ocr_candidate.get("status") != "unverified"
        or mapping.get("status") != "unverified"
        or mapping.get("answers_sha256") != ocr_candidate.get("source_sha256")
        or mapping.get("answers_sha256") != _sha256(answers_pdf)
        or mapping.get("questions_sha256") != questions_candidate.get("source_sha256")
    ):
        raise ValueError("Visual suggestions require matching unverified sources")
    pages = ocr_candidate["pages"]
    questions = {item["id"]: item for item in questions_candidate["questions"]}
    mapped = mapping["answers"]
    if len(questions) != len(mapped) or set(questions) != {item["id"] for item in mapped}:
        raise ValueError("Visual suggestions require one mapped cell per question")
    with closing(pdfium.PdfDocument(str(answers_pdf))) as pdf:
        if len(pdf) != len(pages):
            raise ValueError("Answer PDF and OCR page counts differ")
        rendered = [np.asarray(pdf[i].render(scale=300 / 72).to_pil().convert("L")) for i in range(len(pdf))]
    features = []
    for item in mapped:
        page_number = item["source_page"]
        if not 1 <= page_number <= len(pages):
            raise ValueError("Mapped answer page is outside the PDF")
        features.append(_glyph(
            rendered[page_number - 1], pages[page_number - 1],
            item["source_row"], item["source_column"],
        ))
    known = [index for index, item in enumerate(mapped) if item["candidate_option"] is not None and features[index] is not None]
    missing = [index for index, item in enumerate(mapped) if item["candidate_option"] is None and features[index] is not None]
    result = deepcopy(mapping)
    for item in result["answers"]:
        item["visual_candidate_option"] = None
        item["visual_neighbors_agree"] = 0
        item["visual_similarity_mse"] = None
        item["visual_crosscheck_option"] = None
        item["visual_crosscheck_neighbors_agree"] = 0
        item["visual_crosscheck_similarity_mse"] = None
    for index, item in enumerate(mapped):
        if item["candidate_option"] is not None and features[index] is None:
            result["answers"][index]["flags"].append("ocr_without_visible_glyph")
    if len(known) > 1:
        # Leave each recognized cell out of its own nearest-neighbor search.
        # This can reveal a confident OCR misread without treating the shape
        # classifier as an approved answer key.
        train = np.stack([features[index] for index in known])
        distances = (
            (train * train).sum(axis=1)[:, None]
            + (train * train).sum(axis=1)[None, :]
            - 2 * train @ train.T
        )
        np.fill_diagonal(distances, np.inf)
        neighbor_count = min(5, len(known) - 1)
        nearest = np.argpartition(distances, neighbor_count - 1, axis=1)[:, :neighbor_count]
        nearest_distances = np.take_along_axis(distances, nearest, axis=1)
        nearest = np.take_along_axis(nearest, np.argsort(nearest_distances, axis=1), axis=1)
        for row, index in enumerate(known):
            labels = [mapped[known[position]]["candidate_option"] for position in nearest[row]]
            choice = max(set(labels), key=lambda value: (labels.count(value), -labels.index(value)))
            item = result["answers"][index]
            item["visual_crosscheck_option"] = choice
            item["visual_crosscheck_neighbors_agree"] = labels.count(choice)
            item["visual_crosscheck_similarity_mse"] = round(
                max(0.0, float(distances[row, nearest[row, 0]])) / 768, 6
            )
            if choice != item["candidate_option"]:
                item["flags"].append("visual_ocr_disagreement")
    if known and missing:
        train = np.stack([features[index] for index in known])
        query = np.stack([features[index] for index in missing])
        distances = (
            (query * query).sum(axis=1)[:, None]
            + (train * train).sum(axis=1)[None, :]
            - 2 * query @ train.T
        )
        neighbor_count = min(3, len(known))
        nearest = np.argpartition(distances, neighbor_count - 1, axis=1)[:, :neighbor_count]
        nearest_distances = np.take_along_axis(distances, nearest, axis=1)
        nearest = np.take_along_axis(nearest, np.argsort(nearest_distances, axis=1), axis=1)
        for row, index in enumerate(missing):
            labels = [mapped[known[position]]["candidate_option"] for position in nearest[row]]
            choice = labels[0]
            available = {option["number"] for option in questions[mapped[index]["id"]]["options"]}
            if choice in available:
                item = result["answers"][index]
                item["visual_candidate_option"] = choice
                item["visual_neighbors_agree"] = labels.count(choice)
                item["visual_similarity_mse"] = round(max(0.0, float(distances[row, nearest[row, 0]])) / 768, 6)
                item["flags"].append("visual_suggestion_only")
    result["visual_suggestion_count"] = sum(
        item["visual_candidate_option"] is not None for item in result["answers"]
    )
    result["visual_ocr_disagreement_count"] = sum(
        "visual_ocr_disagreement" in item["flags"] for item in result["answers"]
    )
    result["ocr_without_visible_glyph_count"] = sum(
        "ocr_without_visible_glyph" in item["flags"] for item in result["answers"]
    )
    return result
