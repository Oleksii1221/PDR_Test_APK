# PDR practice website

Python/FastAPI website for 20-question, 20-minute practice exams. The server accepts only a `reviewed_package` produced by the importer on `dev`; it never sends correct answers for unanswered questions. Exams end after all 20 answers, 20 minutes, or a third mistake. Finished exams include explanations and PDR references for review.

## Run locally

Install Python 3.11+ and dependencies, then point the server at a complete reviewed dataset:

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[test]"
$env:PDR_DATASET_PATH = "C:\path\to\reviewed-package\dataset.json"
$env:PDR_DATABASE_PATH = "data\attempts.sqlite3"
.\.venv\Scripts\python.exe -m uvicorn pdr_web.app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. The site refuses an unverified question candidate. A real reviewed package has not yet been completed, so production deployment is pending answer-key and explanation review. Tests use 20 clearly synthetic questions and do not publish them as exam content:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

For an interface preview, run `python tools/create_demo_dataset.py` and point `PDR_DATASET_PATH` to `data/demo/dataset.json`. Every question and explanation in that dataset is explicitly marked as synthetic. The demo file stays outside Git.

GitHub hosts this website's source in the `site` branch. GitHub Pages cannot execute this Python server; deployment needs a Python host. Subscription entitlements and payments are still pending the product/hosting decision and are not claimed as implemented.
