FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    HF_HOME=/app/.cache/huggingface \
    TIKTOKEN_CACHE_DIR=/app/.cache/tiktoken \
    ORT_DISABLE_TELEMETRY=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ffmpeg \
    fontconfig \
    fonts-noto-core \
    && fc-cache -fv \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

COPY scripts/preload_models.py /app/scripts/preload_models.py
RUN python /app/scripts/preload_models.py

RUN pip install --no-cache-dir "botocore[crt]"

COPY . /app

RUN printf '#!/bin/sh\nPYTHONPATH=/app exec python3 -m app.cli "$@"\n' > /usr/local/bin/pramana \
    && chmod +x /usr/local/bin/pramana

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
