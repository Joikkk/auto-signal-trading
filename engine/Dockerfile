# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Jakarta

WORKDIR /app

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    tzdata

COPY engine/requirements.txt /app/engine/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r /app/engine/requirements.txt

RUN mkdir -p /app/data

COPY engine /app/engine

CMD ["python", "-m", "engine.runners.main"]
