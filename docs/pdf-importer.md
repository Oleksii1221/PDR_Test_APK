# Python importer for official HSC PDFs

The importer reads the [HSC question page](https://hsc.gov.ua/index/poslugi/vidacha-posvidchennya-vodiya/pitannya-ta-ispit-z-pdr/). It extracts text and illustrations from the question PDF and uses grid-aware OCR on the separate scanned answer PDF. Every result is a **review candidate** until the answer key is fully reconciled with the official scan.

## Install

Python 3.11 or newer and Tesseract OCR are required. On Windows:

```powershell
uv venv .venv
uv pip install -e .
```

Tesseract can be passed explicitly with `--tesseract` if it is not on `PATH`. The repository ignores `.venv/`, `sources/`, and `build/`.

## Download and import

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli fetch
.\.venv\Scripts\python.exe -m pdr_import.cli questions sources\official\<version>\questions.pdf --out build\import --images
.\.venv\Scripts\python.exe -m pdr_import.cli answers sources\official\<version>\answers.pdf --out build\import
```

The fetch command reads the current links from the HSC page, validates both PDFs, stores an immutable hash-named snapshot, and updates `sources/official/current.json` last. The server currently returns HTTP 403 to command-line requests from this machine. In that case the command exits with an error and does not change the active snapshot. The two official PDFs can also be supplied as local files to the import commands.

Outputs in `build/import/`:

- `questions-candidate.json`: question text, numbered choices, source locations, and optional illustration paths.
- `illustrations/`: rendered question images when `--images` is used.
- `questions-report.json`: structural checks, counts, and errors.
- `answers-ocr-candidate.json`: raw recognized table cells with page and grid coordinates. **It is not a verified answer key.**

On the current local HSC files (order №225, 29.10.2025), the question pass found 2332 unique questions in 65 sections and rendered 1166 illustrations. The scanned answer pass recovered only part of the numeric cells; low-contrast pages and the digit `1` remain ambiguous. No released dataset or website should use this raw OCR output as correct answers. The next importer stage must reconcile every `section + question number` with exactly one answer, check its option range, compare new versions, and stop publication on any unresolved cell or changed answer.

The official PDFs contain no per-question explanations. Those require a separately authored and reviewed layer linked to PDR provisions.
