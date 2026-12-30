"""Build a local, source-linked workspace for reviewing scanned answers."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from PIL import Image, ImageDraw
import pypdfium2 as pdfium


UI_DIR = Path(__file__).parent / "review_ui"


def answer_mapping_sha256(mapping: dict) -> str:
    """Identify the answer cells shown to a reviewer, independent of OCR guesses."""
    fields = ("id", "question_page", "question_row", "source_page", "source_row", "source_column")
    cells = [{field: item[field] for field in fields} for item in mapping["answers"]]
    content = json.dumps(cells, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scan_strip(image: Image.Image, page: dict, row: int, column: int) -> tuple[Image.Image, tuple[int, int]]:
    """Show the selected cell with its neighbors and return its horizontal bounds."""
    horizontal = page["horizontal_lines"]
    local = page["local_vertical_lines"]
    if (
        not 0 <= row < len(horizontal) - 1
        or not 0 <= row < len(local)
        or not 1 <= column <= 8
        or len(local[row]) != 9
    ):
        raise ValueError("Mapped answer coordinate is outside the scanned grid")
    lines = local[row]
    first, last = max(0, column - 2), min(8, column + 1)
    x0, x1 = lines[first], lines[last]
    y0, y1 = horizontal[row], horizontal[row + 1]
    if not (0 <= x0 < x1 <= image.width and 0 <= y0 < y1 <= image.height):
        raise ValueError("Scanned grid is outside the PDF page")
    return image.crop((x0, y0, x1, y1)), (lines[column - 1] - x0, lines[column] - x0)


def _scan_image(
    question_image: Image.Image,
    question_page: dict,
    answer_image: Image.Image,
    answer_page: dict,
    item: dict,
) -> Image.Image:
    question, question_focus = _scan_strip(
        question_image, question_page, item["question_row"], item["source_column"]
    )
    answer, answer_focus = _scan_strip(
        answer_image, answer_page, item["source_row"], item["source_column"]
    )
    width = max(question.width, answer.width) + 16
    result = Image.new("RGB", (width, question.height + answer.height + 48), "white")
    result.paste(question.convert("RGB"), (8, 18))
    result.paste(answer.convert("RGB"), (8, question.height + 42))
    draw = ImageDraw.Draw(result)
    draw.text((8, 3), "QUESTION NUMBER", fill="#172554")
    draw.text((8, question.height + 27), "ANSWER NUMBER", fill="#172554")
    draw.rectangle(
        (8 + question_focus[0], 18, 8 + question_focus[1], 18 + question.height),
        outline="#1d4ed8", width=2,
    )
    draw.rectangle(
        (8 + answer_focus[0], question.height + 42, 8 + answer_focus[1], question.height + 42 + answer.height),
        outline="#1d4ed8", width=2,
    )
    return result


def _safe_illustration(candidate_dir: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or not path.parts or path.parts[0] != "illustrations":
        raise ValueError(f"Invalid illustration path: {relative}")
    source = (candidate_dir / path).resolve()
    if not source.is_relative_to(candidate_dir.resolve()) or not source.is_file():
        raise ValueError(f"Missing or unsafe illustration: {relative}")
    return source


def build_review_workspace(
    questions_json: Path,
    mapping_json: Path,
    ocr_json: Path,
    answers_pdf: Path,
    output_dir: Path,
) -> dict:
    """Create a self-contained local review page without approving OCR output."""
    questions = json.loads(questions_json.read_text(encoding="utf-8"))
    mapping = json.loads(mapping_json.read_text(encoding="utf-8"))
    ocr = json.loads(ocr_json.read_text(encoding="utf-8"))
    if questions.get("schema_version") != 1 or questions.get("status") != "unverified":
        raise ValueError("Expected an unverified question candidate")
    if mapping.get("status") != "unverified" or ocr.get("status") != "unverified":
        raise ValueError("Expected unverified answer mapping and OCR")
    if (
        mapping.get("questions_sha256") != questions.get("source_sha256")
        or mapping.get("answers_sha256") != ocr.get("source_sha256")
        or mapping.get("answers_sha256") != _sha256(answers_pdf)
    ):
        raise ValueError("Question, mapping, OCR, and answer PDF sources differ")
    question_rows = questions.get("questions")
    mapped_rows = mapping.get("answers")
    pages = ocr.get("pages")
    if (
        not isinstance(question_rows, list)
        or not isinstance(mapped_rows, list)
        or not isinstance(pages, list)
        or not question_rows
        or len(question_rows) != len(mapped_rows) == questions.get("question_count") == mapping.get("question_count")
        or len({item["id"] for item in question_rows}) != len(question_rows)
        or [item["id"] for item in question_rows] != [item["id"] for item in mapped_rows]
    ):
        raise ValueError("Question and answer mapping records do not match")
    if output_dir.exists():
        raise FileExistsError(f"Review destination already exists: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pdr-review-", dir=output_dir.parent) as temporary:
        staging = Path(temporary) / "review"
        staging.mkdir()
        scans = staging / "scans"
        scans.mkdir()
        with closing(pdfium.PdfDocument(str(answers_pdf))) as pdf:
            if len(pdf) != len(pages):
                raise ValueError("OCR page count differs from answer PDF")
            rendered: dict[int, Image.Image] = {}

            def page_image(number: int) -> Image.Image:
                if number not in rendered:
                    rendered[number] = pdf[number - 1].render(scale=300 / 72).to_pil().convert("L")
                return rendered[number]

            records = []
            for index, (question, item) in enumerate(zip(question_rows, mapped_rows), start=1):
                question_page_number = item["question_page"]
                answer_page_number = item["source_page"]
                if not 1 <= question_page_number <= len(pages) or not 1 <= answer_page_number <= len(pages):
                    raise ValueError(f"Mapped page is outside answer PDF: {item['id']}")
                filename = f"{index:04d}.webp"
                image = _scan_image(
                    page_image(question_page_number), pages[question_page_number - 1],
                    page_image(answer_page_number), pages[answer_page_number - 1], item,
                )
                image.save(scans / filename, "WEBP", lossless=True, method=4)
                image_paths = []
                for relative in question.get("image_paths", []):
                    source = _safe_illustration(questions_json.parent, relative)
                    target = staging / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not target.exists():
                        shutil.copy2(source, target)
                    image_paths.append(relative.replace("\\", "/"))
                records.append({
                    "id": question["id"],
                    "section": question["section"],
                    "number": question["number"],
                    "text": question["text"],
                    "options": question["options"],
                    "image_paths": image_paths,
                    "scan_image": f"scans/{filename}",
                    "source_page": answer_page_number,
                    "source_row": item["source_row"],
                    "source_column": item["source_column"],
                    "candidate_option": item["candidate_option"],
                    "visual_candidate_option": item.get("visual_candidate_option"),
                    "visual_neighbors_agree": item.get("visual_neighbors_agree", 0),
                    "visual_crosscheck_option": item.get("visual_crosscheck_option"),
                    "visual_crosscheck_neighbors_agree": item.get("visual_crosscheck_neighbors_agree", 0),
                    "flags": item["flags"],
                })
        for name in ("index.html", "review.js", "review.css"):
            shutil.copy2(UI_DIR / name, staging / name)
        metadata = {
            "schema_version": 1,
            "status": "unverified",
            "questions_sha256": mapping["questions_sha256"],
            "answers_sha256": mapping["answers_sha256"],
            "answer_mapping_sha256": answer_mapping_sha256(mapping),
            "question_count": len(records),
            "questions": records,
        }
        (staging / "review-data.json").write_text(
            json.dumps(metadata, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
        staging.rename(output_dir)
    return {"question_count": len(records), "scan_count": len(records)}
