"""Discover and download the official HSC source PDFs.

The HSC currently returns HTTP 403 to unattended requests from this machine.
This module reports that failure and leaves the previous source snapshot intact.
"""

from __future__ import annotations

from contextlib import closing
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urljoin, urlparse
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pypdfium2 as pdfium


SOURCE_PAGE = (
    "https://hsc.gov.ua/index/poslugi/vidacha-posvidchennya-vodiya/"
    "pitannya-ta-ispit-z-pdr/"
)
USER_AGENT = "PDRTestImporter/0.1 (+https://github.com/Oleksii1221/PDR_Test_APK)"
MAX_PDF_BYTES = 150 * 1024 * 1024


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((" ".join(self._text).strip(), self._href))
            self._href = None
            self._text = []


def discover_pdf_urls(html: str, page_url: str = SOURCE_PAGE) -> tuple[str, str, str | None]:
    parser = _Links()
    parser.feed(html)
    question_url: str | None = None
    answer_url: str | None = None
    for label, href in parser.links:
        normalized = " ".join(label.lower().split())
        target = urljoin(page_url, href)
        if "екзаменаційні питання" in normalized and question_url is None:
            question_url = target
        elif "відповіді" in normalized and answer_url is None:
            answer_url = target
    if question_url is None or answer_url is None:
        raise ValueError("Could not find both current PDF links on the HSC page")
    for url in (question_url, answer_url):
        parsed = urlparse(url)
        if parsed.scheme != "https" or not (
            parsed.hostname == "hsc.gov.ua"
            or parsed.hostname and parsed.hostname.endswith(".hsc.gov.ua")
        ):
            raise ValueError(f"Unexpected PDF host: {url}")
        if not parsed.path.lower().endswith(".pdf"):
            raise ValueError(f"Expected PDF link: {url}")
    order = re.search(r"від\s+(\d{2}\.\d{2}\.\d{4})\s*№\s*(\d+)", html)
    order_label = f"{order.group(1)} № {order.group(2)}" if order else None
    return question_url, answer_url, order_label


def _download(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/pdf,text/html"})
    try:
        with urlopen(request, timeout=45) as response:
            data = response.read(MAX_PDF_BYTES + 1)
            if len(data) > MAX_PDF_BYTES:
                raise ValueError(f"PDF exceeds {MAX_PDF_BYTES} bytes: {url}")
            return data
    except HTTPError as error:
        raise OSError(f"HTTP {error.code} while downloading {url}") from error


def _save_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temp_path = Path(temporary.name)
        temporary.write(data)
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def fetch_current_sources(destination: Path, page_url: str = SOURCE_PAGE) -> dict:
    page = _download(page_url).decode("utf-8", errors="replace")
    questions_url, answers_url, order = discover_pdf_urls(page, page_url)
    files = {
        "questions": (questions_url, _download(questions_url)),
        "answers": (answers_url, _download(answers_url)),
    }
    # The page can change while the two large files are downloading. Never
    # label a mixed pair as one official revision.
    current_page = _download(page_url).decode("utf-8", errors="replace")
    if discover_pdf_urls(current_page, page_url) != (questions_url, answers_url, order):
        raise ValueError("HSC source links or order changed during download; retry")
    return _store_sources(destination, files, order, page_url, local=False)


def snapshot_local_sources(destination: Path, questions_pdf: Path, answers_pdf: Path) -> dict:
    """Accept explicitly supplied PDFs without claiming a fresh HSC download."""
    files = {}
    for kind, path in (("questions", questions_pdf), ("answers", answers_pdf)):
        if path.stat().st_size > MAX_PDF_BYTES:
            raise ValueError(f"PDF exceeds {MAX_PDF_BYTES} bytes: {path}")
        files[kind] = (None, path.read_bytes())
    return _store_sources(destination, files, None, None, local=True)


def _store_sources(
    destination: Path,
    files: dict[str, tuple[str | None, bytes]],
    order: str | None,
    page_url: str | None,
    *,
    local: bool,
) -> dict:
    hashes: dict[str, str] = {}
    page_counts: dict[str, int] = {}
    for kind, (url, data) in files.items():
        if not data.startswith(b"%PDF-"):
            raise ValueError(f"Not a PDF: {url}")
        hashes[kind] = hashlib.sha256(data).hexdigest()
        with closing(pdfium.PdfDocument(data)) as document:
            page_counts[kind] = len(document)
        if page_counts[kind] < 1:
            raise ValueError(f"Empty PDF: {url}")

    version = f"hsc-{hashes['questions'][:12]}-{hashes['answers'][:12]}"
    if local:
        version += "-local"
    snapshot = destination / version
    manifest = {
        "version": version,
        "order": order,
        "source_page": page_url,
        "pdfs": {
            kind: {"url": url, "sha256": hashes[kind], "pages": page_counts[kind]}
            for kind, (url, _) in files.items()
        },
    }
    if local:
        manifest["provenance"] = "user_supplied_local_pdf; freshness_unverified"
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    destination.mkdir(parents=True, exist_ok=True)
    if snapshot.exists():
        for kind in files:
            target = snapshot / f"{kind}.pdf"
            if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != hashes[kind]:
                raise ValueError(f"Existing source snapshot is incomplete or corrupted: {snapshot}")
        stored_manifest = snapshot / "manifest.json"
        if not stored_manifest.is_file():
            raise ValueError(f"Existing source snapshot is incomplete: {snapshot}")
        if json.loads(stored_manifest.read_text(encoding="utf-8")) != manifest:
            raise ValueError(f"Existing source snapshot has different provenance: {snapshot}")
    else:
        with tempfile.TemporaryDirectory(prefix=".pdr-source-", dir=destination) as temporary:
            staging = Path(temporary) / version
            staging.mkdir()
            for kind, (_, data) in files.items():
                (staging / f"{kind}.pdf").write_bytes(data)
            (staging / "manifest.json").write_bytes(manifest_bytes)
            staging.rename(snapshot)
    if not local:
        _save_atomic(destination / "current.json", manifest_bytes)
    return manifest
