FROM python:3.12-slim AS builder

WORKDIR /build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install --user -r requirements.txt


FROM python:3.12-slim AS runtime

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/home/app/.local/bin:$PATH

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --system app && \
    useradd --system --gid app --create-home --home-dir /home/app app

COPY --from=builder --chown=app:app /root/.local /home/app/.local

COPY --chown=app:app src/ ./src/
COPY --chown=app:app fixtures/ ./fixtures/
COPY --chown=app:app pyproject.toml main.py ./

RUN mkdir -p /app/data /app/workspace && \
    chown -R app:app /app/data /app/workspace

VOLUME ["/app/data", "/app/workspace"]

USER app

HEALTHCHECK --interval=60s --timeout=10s --start-period=15s --retries=3 \
    CMD python -m src.cli status >/dev/null 2>&1 || exit 1

ENTRYPOINT ["python", "-m", "src.cli"]
CMD ["run"]
