# PDR practice website

Python/FastAPI website for 20-question, 20-minute practice exams. The server accepts only a `reviewed_package` produced by the importer on `dev`; it never sends correct answers for unanswered questions. Exams end after all 20 answers, 20 minutes, or a third mistake. Finished exams include explanations and PDR references for review.

The student chooses a licence category before starting. Each ticket draws 10 road-rule questions, 4 driving-safety questions, 4 vehicle-construction questions for that category, and 2 first-aid questions, following the [HSC's published topic counts](https://kyiv.hsc.gov.ua/2025/09/12/vneseno-zmini-do-testovih-pitan-dlya-skladannya-teoretichnogo-ispitu/). The current HSC PDF labels common sections 1–39 and category sections 40–63. The selector maps these numbered sections to topic pools; an unfamiliar section or a category without enough reviewed questions cannot produce a ticket. Selection within each pool is random. Answer choices are shuffled when the ticket is created, as [HSC describes](https://hsc.gov.ua/2023/01/27/trotuar-uzbichchya-shlyahoprovid-teper-v-testovih-pitannyah-teoretichnogo-ispitu/), and keep their displayed order and numbering after a reload or dataset update. The exact state-exam selection algorithm beyond the published counts is not documented here.

## Run locally

Install Python 3.11+ and dependencies, then point the server at a complete reviewed dataset:

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[test]"
$env:PDR_DATASET_PATH = "C:\path\to\reviewed-package\dataset.json"
$env:PDR_DATABASE_PATH = "data\attempts.sqlite3"
$env:PDR_COOKIE_SECURE = "0" # only for local HTTP preview
.\.venv\Scripts\python.exe -m uvicorn pdr_web.app:app --host 127.0.0.1 --port 8000
```

For later dataset changes without restarting the Python server, use a version catalog as `PDR_DATASET_PATH`. Activate a complete reviewed package from a terminal; the command copies it into an immutable version directory and changes the catalog last:

```powershell
.\.venv\Scripts\python.exe -m pdr_web.datasets --catalog data\catalog.json activate C:\path\to\reviewed-package\dataset.json
$env:PDR_DATASET_PATH = "data\catalog.json"
```

Set `PDR_DATASET_PATH` to the catalog **before starting the server**. Subsequent `activate` commands change the version used for new exams without a restart. Earlier exams keep their original question and image version, including after a server restart. `python -m pdr_web.datasets --catalog data\catalog.json list` shows installed versions; `select <version>` switches back to one of them. The command requires a structurally valid `reviewed_package`, a named reviewer for every answer and explanation, and a matching content hash when present. It cannot prove that a person actually checked the official scan or the explanation. Keep the package private until that review and publication rights are resolved.

Create a login and grant access from a terminal using the same database path. The generated password is printed once; pass it to the user privately and do not store it in Git:

```powershell
.\.venv\Scripts\python.exe -m pdr_web.admin create student@example.com --days 30
.\.venv\Scripts\python.exe -m pdr_web.admin grant student@example.com --days 60
.\.venv\Scripts\python.exe -m pdr_web.admin revoke student@example.com
.\.venv\Scripts\python.exe -m pdr_web.admin reset-password student@example.com
.\.venv\Scripts\python.exe -m pdr_web.admin list
```

`grant` sets a new expiry that many days from now; `revoke` ends access immediately. Only users with active access can start or continue exams and load question illustrations. Sessions belong to one user, expire after 30 days, and are invalidated when the password is reset. On a public host, use HTTPS and leave `PDR_COOKIE_SECURE` at its default value of `1`.

Open `http://127.0.0.1:8000`. The site refuses an unverified question candidate. A real reviewed package has not yet been completed, so production deployment is pending answer-key and explanation review. Tests use 20 clearly synthetic questions and do not publish them as exam content:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

For an interface preview, run `python tools/create_demo_dataset.py` and point `PDR_DATASET_PATH` to `data/demo/dataset.json`. Every question and explanation in that dataset is explicitly marked as synthetic. The demo file stays outside Git.

On Windows, after installing the dependencies above, the preview can be started with:

```powershell
.\scripts\run-preview.ps1 -Demo
```

The preview binds only to `127.0.0.1:8000`; press Ctrl+C in that terminal to stop it. Use `-DatasetPath C:\path\to\reviewed-package\dataset.json` for a complete reviewed package. Both modes keep accounts and exam attempts in ignored `data/preview.sqlite3`. Create a local login with `.\.venv\Scripts\python.exe -m pdr_web.admin --database data\preview.sqlite3 create student@example.com --days 30` in another terminal.

## Host with Docker Compose

The included `Dockerfile` and `compose.yaml` keep the database and versioned packages under `./data`, outside Git. Install Docker Compose on the chosen host. First copy a **complete reviewed package**, including its `illustrations` directory, to `data/incoming/`. Then activate it before starting the server:

```powershell
docker compose build
docker compose run --rm web python -m pdr_web.datasets --catalog /app/data/catalog.json activate /app/data/incoming/dataset.json
docker compose up -d --build
docker compose run --rm web python -m pdr_web.admin --database /app/data/attempts.sqlite3 create student@example.com --days 30
```

The service listens on the host's loopback port 8000. Put an HTTPS reverse proxy in front of it for public access; cookies are secure by default. Back up `data/` regularly, especially `attempts.sqlite3` and the catalog with all referenced package versions. Stop the service with `docker compose down` (which preserves `data/`). Docker is not installed on the current development PC, so the container configuration has not been runtime-tested here.

GitHub hosts this website's source in the `site` branch. GitHub Pages cannot execute this Python server; deployment needs a Python host. Access is granted manually for now; payment collection is not integrated.

## Verify a real imported sample

The importer on `dev` can package 20 selected, scan-reviewed questions from the local official PDFs. After building that package, run the same HTTP flow used by the browser without creating a lasting account or database:

```powershell
.\.venv\Scripts\python.exe tools\verify_real_package.py --dataset C:\path\to\sample-ticket-225\dataset.json
```

The check signs in, starts a category B exam, verifies 20 questions and a 20-minute deadline, loads every illustration, answers the shuffled choices, checks all explanations, and reloads the finished attempt. It checks the **working mechanism** with the supplied dataset; it cannot establish that every answer or explanation in the full HSC bank is correct.
