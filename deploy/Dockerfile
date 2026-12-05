FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.3 /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache
COPY app app
RUN useradd --system app
USER app
ENV PATH=/srv/.venv/bin:$PATH MODEL_DIR=/models
EXPOSE 8000
HEALTHCHECK --interval=10s --start-period=30s CMD python -c "import urllib.request as u; u.urlopen('http://localhost:8000/ready')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "30"]
