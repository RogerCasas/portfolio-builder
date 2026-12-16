# portfolio-builder API image (P5-M1).
# PLAN: slim Python base → install the package (no dev tools) → run as a non-root user →
#       serve with uvicorn on port 8000, with a HEALTHCHECK on /health.

# GOAL: small, current base image. HOW: official python slim. RESULT: small image.
FROM python:3.13-slim

# GOAL: predictable Python behaviour in containers.
# HOW:  no .pyc files, unbuffered logs (so `docker logs` shows output immediately).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# GOAL: install dependencies in a cached layer.
# HOW:  copy only packaging files + source, then pip install the package itself.
# RESULT: rebuilds are fast while dependencies don't change.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# GOAL: don't run the server as root. HOW: create and switch to an unprivileged user.
RUN useradd --create-home appuser
USER appuser

EXPOSE 8000

# GOAL: let Docker (and later a host) know if the app is alive.
# HOW:  call /health with Python's stdlib (no curl in slim images).
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"

CMD ["uvicorn", "portfolio_builder.main:app", "--host", "0.0.0.0", "--port", "8000"]
