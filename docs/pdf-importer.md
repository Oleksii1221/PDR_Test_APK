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
.\.venv\Scripts\python.exe -m pdr_import.cli map-answers `
  --questions build\import\questions-candidate.json `
  --ocr build\import\answers-ocr-candidate.json `
  --answers-pdf sources\official\<version>\answers.pdf `
  --out build\import
```

The fetch command reads the current links from the HSC page, downloads both PDFs, then checks the page again. If the links or order changed mid-download, it stops and can be retried. It validates both PDFs, writes a complete hash-named snapshot in a temporary directory, and updates `sources/official/current.json` last. A failed write leaves no partial snapshot. The server currently returns HTTP 403 to command-line requests from this machine. In that case the command exits with an error and does not change the active snapshot. The two official PDFs can also be supplied as local files to the import commands.

Once the official server allows command-line downloads, one command can fetch both PDFs, extract questions and illustrations, OCR and map the answer table, and build a local review page:

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli refresh
```

It stores each source version under `sources/official/` and the corresponding **unverified** candidate under `build/updates/<source-version>-import<revision>/`. Repeating it with unchanged PDFs and the same importer revision reuses the complete candidate; an importer update creates a new review candidate without overwriting the previous one. A failed import leaves no partial version in `build/updates/`. The command does not publish answers or switch the website's dataset. On this machine the initial fetch currently fails with HTTP 403, so an unattended schedule here cannot yet run successfully.

For PDFs downloaded separately from the official page, run the same pipeline with explicit local inputs:

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli refresh `
  --local-questions sources\hsc-2025-10-29-225\questions.pdf `
  --local-answers sources\hsc-2025-10-29-225\answers.pdf
```

This creates a separate `-local` snapshot and marks its freshness as unverified. It never updates `sources/official/current.json` or claims to have fetched the PDFs itself. Repeating `refresh` for the same source and importer revision also refreshes changed review-page controls without re-extracting the PDFs or replacing scan images.
The review page for this local version is under `build/updates/<source-version>-local-import<revision>/review/`; serve that directory with `python -m http.server 8765 --bind 127.0.0.1 --directory <review-directory>` and open `http://127.0.0.1:8765`.

The complete local run on the stored order №225 PDFs produced 2332 question records, 1166 illustrations, and 2332 scan crops. Separating printed question-number cells raised exact number readings from 1190 to 2150 and corrected 16 answer-cell alignments. Rejecting OCR digits from cells with no visible digit-region ink leaves 2059 in-range answer suggestions; every suggestion still needs confirmation against the scan, and 273 answers remain unreadable to this OCR pass. The latest local review candidate also flags 24 OCR/shape disagreements and 16 OCR cells without a visible glyph, for 40 priority checks. The ignored local backup `sources/hsc-2025-10-29-225/scan-reviewed-import7-55-5drafts-unapproved.json` has 55 scan-checked answers, including 39 of the 40 priority cells, and five original explanation drafts awaiting review. The remaining cell `62:8` is too faint for confident transcription from this scan. An independent dataset and OCR both suggest option 2 for it, but agreement does not replace reading the official scan. This targeted sample does not establish the accuracy of the remaining OCR suggestions.

## Compare source versions

The next successfully prepared version gets `changes.json` beside its `manifest.json`. It compares question text, choices, illustration bytes, answer-table coordinates, and OCR answer suggestions with the previous prepared version recorded in `build/updates/latest-prepared.json`. Changed cells appear under `answer_cell_changed` and in `requires_answer_review_ids`. That pointer tracks only **prepared candidates**, never the website's approved dataset. A changed answer PDF sets `requires_full_answer_review` even if all recognized digits appear unchanged.

You can also compare two candidate directories directly:

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli diff `
  --old build\updates\<old-version>\candidate `
  --new build\updates\<new-version>\candidate `
  --out build\changes.json
```

The report is an unverified review aid. A zero `changed_question_count` means the extracted question fields matched; it does not certify that the official PDFs or correct answers are unchanged.

Outputs in `build/import/`:

- `questions-candidate.json`: question text, numbered choices, source locations, and optional illustration paths.
- `illustrations/`: rendered question images when `--images` is used.
- `questions-report.json`: structural checks, counts, and errors.
- `answers-ocr-candidate.json`: raw recognized table cells with page and grid coordinates. **It is not a verified answer key.**
- `answers-mapped-candidate.json`: one proposed answer-table cell per question ID, plus OCR suggestions and uncertainty flags. It remains unverified.
- `answers-review-worksheet.csv`: question ID, OCR and visual digit suggestions, scan page/row/column, and uncertainty flags for human review. It cannot be passed directly to `package`.

To inspect the scan beside every question and record reviewed answers and explanations, build a **local-only** review page:

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli review `
  --questions build\import\questions-candidate.json `
  --mapping build\import\answers-mapped-candidate.json `
  --ocr build\import\answers-ocr-candidate.json `
  --answers-pdf sources\official\<version>\answers.pdf `
  --out build\review
.\.venv\Scripts\python.exe -m http.server 8765 --bind 127.0.0.1 --directory build\review
```

Open `http://127.0.0.1:8765`. The page shows each question, its illustrations, nearby cells from the official answer scan, and unverified OCR and visual digit suggestions. The visual method compares digit shapes with cells recognized by OCR; it also checks recognized cells against their nearest shapes **excluding the cell itself**. OCR/shape disagreements and OCR results without a visible glyph are marked for priority review. These checks never replace or approve an answer; neighbor agreement and image similarity are **not probabilities or proof of correctness**. For faint scan cells, the page can enlarge the image and increase display contrast without changing its source file. The reviewer may insert an OCR or visual hint into the answer field, but this never confirms the scan; **Зберегти і далі** advances only after explicit confirmation. Explanation drafts can be saved and cleared independently of scan confirmation. An explanation needs its own confirmation checkbox after checking the selected answer and source; editing the explanation, references, or selected answer clears that confirmation. The page links to the current official PDR text and can jump to the next unapproved explanation. It stores work in that browser's local storage, offers a JSON backup, and exports answer and explanation CSV files for inspection. Its storage and backups are tied to the exact answer-cell mapping as well as both PDFs. After a mapping correction, use `carry-review` to transfer only unchanged, checked rows; importing an old backup directly is rejected. Keep the review directory and backups private. The package command accepts the JSON backup, not the CSV exports.

On the current local HSC files (order №225, 29.10.2025), the question pass found 2332 unique questions in 65 sections and rendered 1166 illustrations. The answer-table mapper places all 2332 IDs at scan coordinates and suggests 2059 in-range OCR digits; the other 273 have no usable OCR answer. The visual method adds 223 **unverified** suggestions among those 273, leaving 50 without either suggestion. Digit-region ink scoring corrected seven earlier misaligned cells. Separate OCR of printed question-number cells corrected 16 more cells in sections 35 and 52; those positions were checked against the scan. Four OCR digits previously came from neighboring cells rather than the mapped digit region and are now withheld. Several local scan cells appear blank, including 35:54 and 35:56; do not infer their answers from a neighboring cell or an independent dataset. The scan is skewed, and either method can still be wrong or assigned to the wrong cell. No released dataset or website should use these candidates as a correct answer key. A reviewer must check the scan and provide a complete JSON review backup. Future versions must be compared against the previous reviewed version before publication.

The official PDFs contain no per-question explanations. [Green Way's editorial policy](https://green-way.com.ua/uk/test-pdd/editorial-policy) says its experts write and review its explanations using legislation, official resolutions, and HSC releases. Their texts are a separate editorial layer, not a downloadable official HSC explanation key. Our explanations require original writing and review linked to current PDR provisions.

For bulk drafting, export every question to a CSV after saving a JSON review backup. The CSV includes the question, choices, any checked answer, and a fingerprint of the exact question text, choices, and illustrations. Fill `explanation` and `pdr_references` together, then merge the CSV into a **new** JSON backup and import it in the review page. The merge confirms neither answers nor explanations; changing a draft clears any previous explanation approval. It rejects a changed question, a different answer-cell mapping, duplicate IDs, or an attempt to silently replace an existing draft; use `--replace` only for an intentional revision. Keep the CSV and backups outside Git.

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli export-explanations `
  --review build\local-updates\<version>\review `
  --backup sources\pdr-review-backup.json `
  --out sources\explanation-drafts.csv
.\.venv\Scripts\python.exe -m pdr_import.cli merge-explanations `
  --review build\local-updates\<version>\review `
  --backup sources\pdr-review-backup.json `
  --csv sources\explanation-drafts.csv `
  --out sources\pdr-review-with-drafts.json
```

## Compare a separate answer reading

If a separately obtained answer dataset is available, compare it with our scan suggestions to prioritize manual review. The optional input shown below uses `questions.json` with `section`, `number`, and `correctNumber` fields. Keep any third-party data outside Git and check its terms before use.

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli audit-reference `
  --mapping build\updates\<version>\candidate\answers-mapped-candidate.json `
  --reference sources\reference-pdr-test\data\questions.json `
  --out build\reference-audit.json
```

The report lists OCR disagreements, visual-hint disagreements, and cells without a hint. Matching readings are useful diagnostics but do not approve an answer; the scanned official table remains the source for review. Section 33 in the independent dataset may be split into subtopics, while the official PDF uses continuous question numbers. The audit normalizes those IDs and rejects a reference with missing or duplicate IDs. Neither the reference dataset nor its answers enter the site package.

## Reuse reviews after a source update

If a later **question** PDF changes while the **answer** PDF stays byte-for-byte identical, transfer previously checked rows to the new local review page:

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli carry-review `
  --old-review build\updates\<old-version>\review `
  --old-backup sources\pdr-review-backup.json `
  --new-review build\updates\<new-version>\review `
  --out sources\carried-review-backup.json
```

Import `carried-review-backup.json` with **Відновити копію** on the new review page. Only rows with identical question text, options, illustration bytes, and answer-table coordinates are copied. A changed answer PDF stops the transfer entirely, even when OCR suggestions look the same. Changed or removed questions remain unreviewed. Keep both backup files private and do not overwrite the original.

## Build a site dataset after review

The raw OCR file is never accepted as an answer key. Complete the local review page for every question, including original explanations and PDR references, then use **Зберегти копію** to export the JSON backup. The backup records the two PDF hashes and the exact answer-cell mapping. CSV exports are available for inspection, but cannot create a site dataset.

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli package `
  --candidate build\import\questions-candidate.json `
  --mapping build\import\answers-mapped-candidate.json `
  --questions-pdf sources\hsc-2025-10-29-225\questions.pdf `
  --answers-pdf sources\hsc-2025-10-29-225\answers.pdf `
  --review-backup sources\pdr-review-backup.json `
  --out build\packages\hsc-reviewed
```

The command requires complete, unique question IDs, a correct option within each question's choices, an answer-source page matching the mapped cell, explicit scan confirmation, a reviewer, an explanation, a PDR reference, and separate explanation approval with a named reviewer. It verifies both PDF hashes and the answer-cell mapping, copies illustrations, and writes `dataset.json` only after validation. It refuses to overwrite an existing package. Its `reviewed_package` status means the supplied backup passed structural checks; the program cannot confirm that a reviewer read the scan or that an explanation is legally accurate. Keep review backups outside the public repository until their contents have been checked and publication rights are resolved.

## Small real-question prototype

For a local end-to-end demonstration, `package --ids-file` accepts a JSON array of selected IDs instead of requiring reviewed content for all 2332 questions. Every selected answer and explanation must still pass the same source-hash and review checks. The current workspace contains a source-bound, ignored 20-question review backup at `sources/hsc-2025-10-29-225/sample-ticket-reviewed-20.json`; its original explanations are in the same ignored directory. The committed `examples/sample-ticket-225-ids.json` selects 10 rules, 4 safety, 4 category B, and 2 first-aid questions from that backup. This sample checks the workflow and repeats the same 20 questions on every attempt; it is not a complete question bank.

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli package `
  --candidate build\local-updates\hsc-1aa8cb2f9526-40d2db5467af-local-import7\candidate\questions-candidate.json `
  --mapping build\local-updates\hsc-1aa8cb2f9526-40d2db5467af-local-import7\candidate\answers-mapped-candidate.json `
  --questions-pdf sources\hsc-2025-10-29-225\questions.pdf `
  --answers-pdf sources\hsc-2025-10-29-225\answers.pdf `
  --review-backup sources\hsc-2025-10-29-225\sample-ticket-reviewed-20.json `
  --ids-file examples\sample-ticket-225-ids.json `
  --out build\packages\sample-ticket-225
```

The resulting `build/packages/sample-ticket-225/dataset.json` can be given to the website's `scripts/run-preview.ps1 -DatasetPath ...` command on the separate `site` branch. Its login is created with `pdr_web.admin` as described in the website README. On this machine the 20-question package was activated locally and exercised through the exam API: 20 answers, 20 explanations, category B topic counts, illustrations, and a completed result all worked. The official PDF contains no explanations; for new questions, write original drafts in an explanation CSV, merge them into a matching review backup, and confirm them separately before packaging.

To repeat the end-to-end HTTP check against that package, run this from the `site` worktree (with its `.venv` installed):

```powershell
.\.venv\Scripts\python.exe tools\verify_real_package.py --dataset C:\Users\Kico\Documents\PycharmProjects\PDR_Test_APK\build\packages\sample-ticket-225\dataset.json
```

The check creates a temporary account and database, completes all 20 answers, checks all explanations and images, and verifies that the result persists after reload. A fresh local-PDF import and package produced byte-identical candidate and package files to the earlier sample; the same package was also checked in a browser through login, answering, reload, early finish, and the 20-question review. This verifies the sample workflow, not the unreviewed remainder of the bank or unattended HSC downloads.

## Continue review across backups

The local order №225 work has two source-matched backups: the 20-question sample and a separate set of 55 scan-checked answers. Merge them into one private backup before continuing work. The command rejects a changed PDF or answer-cell mapping and conflicting checked answers; an approved explanation takes precedence over a different unapproved draft.

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli merge-reviews `
  --review build\skeleton-verification\hsc-1aa8cb2f9526-40d2db5467af-local-import7\review `
  --backups sources\hsc-2025-10-29-225\sample-ticket-reviewed-20.json sources\hsc-2025-10-29-225\scan-reviewed-import7-55-5drafts-unapproved.json `
  --out sources\hsc-2025-10-29-225\combined-reviewed-import7-71.json
```

The resulting private backup has **71 distinct scan-checked answers and 20 checked explanations**. The other 2261 answers still need scan review. Restore the merged backup in the local review page using **Відновити копію**. The page can jump to the next scan-checked question without a checked explanation. Export only those 51 rows to a source-bound CSV for drafting:

```powershell
.\.venv\Scripts\python.exe -m pdr_import.cli export-explanations `
  --review build\skeleton-verification\hsc-1aa8cb2f9526-40d2db5467af-local-import7\review `
  --backup sources\hsc-2025-10-29-225\combined-reviewed-import7-71.json `
  --pending-reviewed-only `
  --out sources\hsc-2025-10-29-225\pending-51-explanations.csv
```

Drafting does not confirm an explanation. Import the edited CSV with `merge-explanations`, then check each text and source in the review page. Keep the PDF files, merged backup, and draft CSV outside Git; the site package still accepts only rows with both checks.

The local scan transcription for `53:39` is 1, but its answer glyph is too faint to read confidently, and the question's technical meaning conflicts with that choice. Separate [PDR Test Center](https://pdrtest.com/question/53.39) and [ТестиПДР](https://testypdr.com/questions/49-49) pages identify choice 4. This is an unresolved discrepancy, not a correction copied into our answer key. The packager blocks `53:39` for this exact PDF pair until the official cell and source rule are resolved. A matching independent dataset alone did not catch this conflict.
