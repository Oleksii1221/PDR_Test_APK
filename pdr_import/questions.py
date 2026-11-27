"""Extract question text, options, and illustration locations from the HSC PDF."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

import pdfplumber


HEADING = re.compile(r"^(?P<section>\d+(?:\.\d+)?)\.(?!\d)\s*(?P<title>.+)$")
OPTION = re.compile(r"^\s*(?P<number>\d+)(?:\)|\.(?!\d))\s*(?P<text>.*)$")
PAGE_NUMBER = re.compile(r"^\d+$")


@dataclass
class Option:
    number: int
    text: str


@dataclass
class Illustration:
    page: int
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass
class Question:
    section: str
    number: int
    text: str
    options: list[Option] = field(default_factory=list)
    illustrations: list[Illustration] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)

    @property
    def id(self) -> str:
        return f"{self.section}:{self.number}"


def _is_bold(line: dict) -> bool:
    chars = line.get("chars") or []
    return bool(chars and "bold" in chars[0].get("fontname", "").lower())


def _is_upper_heading(text: str) -> bool:
    letters = [char for char in text if char.isalpha()]
    return bool(letters) and all(char.upper() == char for char in letters)


def _append_text(existing: str, continuation: str) -> str:
    continuation = continuation.strip()
    if not continuation:
        return existing
    if not existing:
        return continuation
    # A line-wrap hyphen continues the same word. Other wraps separate words.
    if existing.endswith("-"):
        return existing[:-1] + continuation
    return existing + " " + continuation


def extract_questions(pdf_path: str | Path) -> list[Question]:
    questions: list[Question] = []
    section: str | None = None
    current: Question | None = None
    active_option: Option | None = None
    in_heading = False

    with pdfplumber.open(pdf_path) as pdf:
        for page_number, page in enumerate(pdf.pages, start=1):
            events: list[tuple[float, int, str, dict]] = []
            for line in page.extract_text_lines():
                events.append((line["top"], 1, "line", line))
            for image in page.images:
                events.append((image["top"], 0, "image", image))
            events.sort(key=lambda item: (item[0], item[1]))

            for _, _, kind, item in events:
                if kind == "image":
                    if current is not None and not (
                        item["x1"] - item["x0"] < 20
                        and item["bottom"] - item["top"] < 20
                    ):
                        current.illustrations.append(
                            Illustration(
                                page=page_number,
                                x0=item["x0"],
                                top=item["top"],
                                x1=item["x1"],
                                bottom=item["bottom"],
                            )
                        )
                        if page_number not in current.pages:
                            current.pages.append(page_number)
                    continue

                value = item["text"].strip()
                if not value or PAGE_NUMBER.fullmatch(value):
                    continue
                match = HEADING.match(value)
                if match and _is_bold(item) and _is_upper_heading(match["title"]):
                    section = match["section"]
                    current = None
                    active_option = None
                    in_heading = True
                    continue
                if match and (
                    _is_bold(item)
                    or (
                        current is not None
                        and match["section"].isdigit()
                        and int(match["section"]) == current.number + 1
                        and len(current.options) >= 2
                    )
                ):
                    if section is None:
                        raise ValueError(
                            f"Question before section on PDF page {page_number}: {value[:80]}"
                        )
                    current = Question(
                        section=section,
                        number=int(match["section"]),
                        text=match["title"].strip(),
                        pages=[page_number],
                    )
                    questions.append(current)
                    active_option = None
                    in_heading = False
                    continue
                if in_heading:
                    continue
                if current is None:
                    continue
                if page_number not in current.pages:
                    current.pages.append(page_number)
                option_match = OPTION.match(value)
                if option_match:
                    active_option = Option(
                        number=int(option_match["number"]),
                        text=option_match["text"].strip(),
                    )
                    current.options.append(active_option)
                elif current.id == "45:16" and not _is_bold(item):
                    # This official source question prints three choices without
                    # numerals. Their printed order is the answer-key order.
                    active_option = Option(number=len(current.options) + 1, text=value)
                    current.options.append(active_option)
                elif active_option is not None:
                    active_option.text = _append_text(active_option.text, value)
                else:
                    current.text = _append_text(current.text, value)

    return questions
