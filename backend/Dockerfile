# Build from the repository root: docker build -f backend/Dockerfile -t opspilot-local .
FROM ghcr.io/astral-sh/uv:0.12.23@sha256:61d393e44e249f2e4b526b6c7ddcecce245946826e608e11c93ad4f5bba55b21 AS uv
FROM python:3.13.16-slim-trixie@sha256:cf50a4f6ac4f026458b08d5222023d700ac806410dff5e9ca8728fa44f2b850f AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.13.16-slim-trixie@sha256:cf50a4f6ac4f026458b08d5222023d700ac806410dff5e9ca8728fa44f2b850f AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend:/app \
    PATH=/app/.venv/bin:$PATH \
    OPSPILOT_ENV=production
WORKDIR /app
COPY --from=dependencies --chown=10001:10001 /app/.venv /app/.venv
COPY --chown=10001:10001 backend/app ./backend/app
COPY --chown=10001:10001 backend/migrations ./backend/migrations
COPY --chown=10001:10001 alembic.ini ./
# Frozen fixture provenance is checked inside the bootstrap transaction.
COPY --chown=10001:10001 data/__init__.py data/validate.py data/generate.py data/CONTRACT.md ./data/
COPY --chown=10001:10001 data/policies ./data/policies
COPY --chown=10001:10001 data/processed/n05 ./data/processed/n05
COPY --chown=10001:10001 data/retrieval/n13-model.json ./data/retrieval/n13-model.json
# Runtime installs no packages. Remove the base installer and its embedded wheel;
# the locked application environment is already complete and remains untouched.
RUN /usr/local/bin/python -m pip uninstall --yes pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip/_bundled
USER 10001:10001
EXPOSE 8000
# Worker: python -m app.container worker; override healthcheck with probe-worker.
HEALTHCHECK --interval=15s --timeout=15s --start-period=30s --retries=3 \
    CMD ["python", "-m", "app.container", "probe-api"]
CMD ["python", "-m", "app.container", "api"]
