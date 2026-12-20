# API, worker and beat image (same code, different command). Build from the repository root:
#   docker build -f backend/Dockerfile .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.cache/huggingface \
    TOKENIZERS_PARALLELISM=false

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
# CPU-only PyTorch wheel (the default wheel pulls in CUDA libraries the encoder never uses).
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.5.1 \
    && pip install -r backend/requirements.txt

COPY backend/ backend/
COPY machine_learning/ machine_learning/
COPY scripts/ scripts/
COPY data/curated/ data/curated/
COPY data/checksums.json data/checksums.json
COPY reports/ reports/

# Bake the pinned encoder into the image so containers run with HF_HUB_OFFLINE=1.
RUN python -c "from machine_learning.retrieval.encoder import get_encoder; get_encoder()" \
    && useradd --create-home --uid 10001 resolveai \
    && mkdir -p /app/storage/attachments /app/storage/reports \
    && chown -R resolveai:resolveai /app/storage /app/.cache /app/data /app/reports
USER resolveai

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
