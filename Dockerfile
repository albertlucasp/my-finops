# The push receiver, as one small container for Cloud Run.
#
#   docker build -t finops-push .
#   docker run -p 8080:8080 --env-file .env -e PUSH_VERIFY_TOKEN=false finops-push
#
# Only the receiver's code and dependencies go in: no dbt, no dashboard, no
# tests. The marts are views, so nothing needs rebuilding after a sync.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Dependencies first, code second: Docker caches each layer, so a code-only
# change rebuilds in seconds instead of reinstalling every package.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[realtime]"

# Don't run as root inside the container.
RUN useradd --create-home finops
USER finops

# Cloud Run tells the container which port to listen on via $PORT.
CMD ["sh", "-c", "exec uvicorn finops.realtime.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
