"""Read scanned HSC answer tables with grid-aware OCR.

The source PDF uses paired rows: question numbers, then answer-option numbers.
Grid detection keeps the OCR inside individual cells and makes the result
checkable against the independently extracted question PDF.
"""

from __future__ import annotations

from bisect import bisect_right
from contextlib import closing
import csv
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
import shutil
import subprocess

import numpy as np
from PIL import Image
import pypdfium2 as pdfium


@dataclass
class TablePage:
    page: int
    rows: list[list[int | None]]
    horizontal_lines: list[int]
    vertical_lines: list[int]
    local_vertical_lines: list[list[int]]


def _runs(indices: np.ndarray, gap: int) -> list[tuple[int, int]]:
    if not len(indices):
        return []
    runs: list[tuple[int, int]] = []
    start = previous = int(indices[0])
    for raw in indices[1:]:
        current = int(raw)
        if current - previous > gap:
            runs.append((start, previous))
            start = current
        previous = current
    runs.append((start, previous))
    return runs


def _longest_grid_chain(candidates: list[int]) -> list[int]:
    chains: list[list[int]] = []
    for current in candidates:
        parents = [chain for chain in chains if 43 <= current - chain[-1] <= 75]
        best = max(parents, key=len) if parents else []
        chains.append([*best, current])
    chain = max(chains, key=len, default=[])
    # A page can have a short vertical gap inside its table. The strict chain
    # finds the real grid start (avoiding title rules on page one); only then
    # extend downward across slightly wider gaps.
    for current in candidates:
        if chain and 43 <= current - chain[-1] <= 100:
            chain.append(current)
    return chain


def detect_grid(image: np.ndarray) -> tuple[list[int], list[int]]:
    """Find the eight answer columns and the printed table row boundaries."""
    height, width = image.shape
    horizontal_ink = image < 245
    left, right = int(width * 0.12), int(width * 0.67)
    horizontal_score = horizontal_ink[:, left:right].sum(axis=1)
    threshold = max(450, int(horizontal_score.max() * 0.42))
    horizontal_candidates = [
        int((start + end) / 2)
        for start, end in _runs(np.flatnonzero(horizontal_score > threshold), gap=4)
    ]
    horizontal = _longest_grid_chain(horizontal_candidates)
    if len(horizontal) < 10:
        raise ValueError(f"Answer table grid has only {len(horizontal)} row lines")

    vertical_ink = image[horizontal[0] : horizontal[-1], :] < 220
    vertical_score = vertical_ink.sum(axis=0)
    vertical_threshold = max(int(vertical_score.max() * 0.65), int(height * 0.12))
    vertical_candidates = [
        start + int(np.argmax(vertical_score[start : end + 1]))
        for start, end in _runs(
            np.flatnonzero(vertical_score > vertical_threshold), gap=18
        )
    ]
    # Left columns hold section names and row labels. The rightmost nine grid
    # lines delimit exactly eight numeric cells.
    vertical = vertical_candidates[-9:]
    if len(vertical) != 9 or any(
        not 95 <= next_line - line <= 175
        for line, next_line in zip(vertical, vertical[1:])
    ):
        raise ValueError(f"Answer table has unexpected column lines: {vertical_candidates}")
    return horizontal, vertical


def detect_local_vertical_lines(
    image: np.ndarray, horizontal: list[int], vertical: list[int]
) -> list[list[int]]:
    """Track skewed grid lines per row, interpolating occasional faint lines."""
    observations: list[list[int | None]] = []
    offsets: list[int | None] = []
    for row in range(len(horizontal) - 1):
        y0, y1 = horizontal[row] + 8, horizontal[row + 1] - 8
        found: list[int | None] = []
        for approximate in vertical:
            x0 = max(0, approximate - 18)
            x1 = min(image.shape[1], approximate + 19)
            score = (image[y0:y1, x0:x1] < 180).sum(axis=0)
            found.append(
                x0 + int(score.argmax())
                if len(score) and int(score.max()) >= max(10, int((y1 - y0) * 0.3))
                else None
            )
        observations.append(found)
        shifts = [position - approximate for position, approximate in zip(found, vertical) if position is not None]
        offsets.append(int(np.median(shifts)) if shifts else None)
    known = [(row, offset) for row, offset in enumerate(offsets) if offset is not None]
    if not known:
        raise ValueError("Could not track any vertical answer grid lines")
    local_rows: list[list[int]] = []
    for row, found in enumerate(observations):
        shift = offsets[row]
        if shift is None:
            shift = min(known, key=lambda item: abs(item[0] - row))[1]
        lines = [
            position if position is not None and abs(position - approximate - shift) <= 8 else approximate + shift
            for position, approximate in zip(found, vertical)
        ]
        if any(not 95 <= end - start <= 175 for start, end in zip(lines, lines[1:])):
            lines = [approximate + shift for approximate in vertical]
        local_rows.append(lines)
    return local_rows


def _tesseract_path(explicit: str | Path | None) -> str:
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise FileNotFoundError(f"Tesseract not found: {path}")
        return str(path)
    found = shutil.which("tesseract")
    if found:
        return found
    default = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if default.is_file():
        return str(default)
    raise FileNotFoundError("Tesseract OCR is required; pass --tesseract PATH")


def recognize_separated_cells(
    image: np.ndarray, horizontal: list[int], local_lines: list[list[int]],
    row_indices: list[int], tesseract: str | Path | None = None,
) -> dict[int, list[int | None]]:
    """OCR number cells with wide gaps so adjacent question numbers do not merge."""
    from io import BytesIO

    pitch_x, pitch_y = 200, 104
    result: dict[int, list[int | None]] = {}
    for first in range(0, len(row_indices), 2):
        batch = row_indices[first:first + 2]
        canvas = Image.new("L", (8 * pitch_x, len(batch) * pitch_y), 255)
        for batch_row, row in enumerate(batch):
            y0, y1 = horizontal[row] + 8, horizontal[row + 1] - 8
            for column in range(8):
                x0, x1 = local_lines[row][column] + 6, local_lines[row][column + 1] - 6
                crop = image[y0:y1, x0:x1]
                if crop.shape[1] > pitch_x - 20 or crop.shape[0] > pitch_y - 20:
                    raise ValueError("Answer grid cell exceeds separated OCR spacing")
                canvas.paste(Image.fromarray(crop), (column * pitch_x + 10, batch_row * pitch_y + 10))
        encoded = BytesIO()
        canvas.save(encoded, format="PNG")
        process = subprocess.run(
            [_tesseract_path(tesseract), "stdin", "stdout", "--psm", "6", "-l", "eng",
             "-c", "tessedit_char_whitelist=0123456789", "tsv"],
            input=encoded.getvalue(), capture_output=True, check=True,
        )
        cells: list[list[list[tuple[int, str]]]] = [[[] for _ in range(8)] for _ in batch]
        for token in csv.DictReader(StringIO(process.stdout.decode("utf-8-sig")), delimiter="\t"):
            value = token["text"].strip()
            if not value.isdigit():
                continue
            x = int(token["left"]) + int(token["width"]) // 2
            y = int(token["top"]) + int(token["height"]) // 2
            batch_row, column = y // pitch_y, x // pitch_x
            if 0 <= batch_row < len(batch) and 0 <= column < 8:
                cells[batch_row][column].append((x, value))
        for batch_row, row in enumerate(batch):
            result[row] = []
            for tokens in cells[batch_row]:
                value = "".join(text for _, text in sorted(tokens))
                result[row].append(int(value) if value and len(value) <= 3 else None)
    return result


def read_table_page(
    image: np.ndarray,
    page_number: int,
    tesseract: str | Path | None = None,
) -> TablePage:
    horizontal, vertical = detect_grid(image)
    local_lines = detect_local_vertical_lines(image, horizontal, vertical)
    left = max(0, min(lines[0] for lines in local_lines) - 5)
    right = min(image.shape[1], max(lines[-1] for lines in local_lines) + 5)
    top, bottom = horizontal[0], horizontal[-1]
    cleaned = np.where(image[top:bottom, left:right] < 220, 0, 255).astype(np.uint8)
    for row, lines in enumerate(local_lines):
        y0, y1 = horizontal[row] - top, horizontal[row + 1] - top
        for line in lines:
            local = line - left
            cleaned[y0:y1, max(0, local - 3) : min(cleaned.shape[1], local + 4)] = 255
    for line in horizontal:
        local = line - top
        cleaned[max(0, local - 7) : min(cleaned.shape[0], local + 8), :] = 255

    # stdin/stdout avoids temporary OCR images and keeps source PDFs untouched.
    image_buffer = StringIO()
    from io import BytesIO

    encoded = BytesIO()
    Image.fromarray(cleaned).save(encoded, format="PNG")
    result = subprocess.run(
        [
            _tesseract_path(tesseract),
            "stdin",
            "stdout",
            "--psm",
            "6",
            "-l",
            "eng",
            "-c",
            "tessedit_char_whitelist=0123456789",
            "tsv",
        ],
        input=encoded.getvalue(),
        capture_output=True,
        check=True,
    )
    image_buffer.write(result.stdout.decode("utf-8-sig"))
    image_buffer.seek(0)

    cells: list[list[list[tuple[int, str]]]] = [
        [[] for _ in range(8)] for _ in range(len(horizontal) - 1)
    ]
    for token in csv.DictReader(image_buffer, delimiter="\t"):
        value = token["text"].strip()
        if not value or not value.isdigit():
            continue
        x = left + int(token["left"]) + int(token["width"]) // 2
        y = top + int(token["top"]) + int(token["height"]) // 2
        row = bisect_right(horizontal, y) - 1
        column = bisect_right(local_lines[row], x) - 1 if 0 <= row < len(local_lines) else -1
        if 0 <= row < len(cells) and 0 <= column < 8:
            cells[row][column].append((x, value))

    rows: list[list[int | None]] = []
    for cells_in_row in cells:
        row_values: list[int | None] = []
        for cell in cells_in_row:
            combined = "".join(value for _, value in sorted(cell))
            row_values.append(int(combined) if combined else None)
        rows.append(row_values)
    return TablePage(page_number, rows, horizontal, vertical, local_lines)


def extract_answer_tables(
    pdf_path: str | Path,
    tesseract: str | Path | None = None,
    *,
    max_pages: int | None = None,
) -> list[TablePage]:
    tables: list[TablePage] = []
    with closing(pdfium.PdfDocument(str(pdf_path))) as pdf:
        count = len(pdf) if max_pages is None else min(len(pdf), max_pages)
        for page_index in range(count):
            image = np.asarray(
                pdf[page_index].render(scale=300 / 72).to_pil().convert("L")
            )
            tables.append(read_table_page(image, page_index + 1, tesseract))
    return tables
