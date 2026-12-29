FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY pdr_web ./pdr_web
RUN pip install --no-cache-dir .

ENV PDR_DATASET_PATH=/app/data/catalog.json \
    PDR_DATABASE_PATH=/app/data/attempts.sqlite3 \
    PDR_COOKIE_SECURE=1

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "pdr_web.app:app", "--host", "0.0.0.0", "--port", "8000"]
