# SignalDeck as a hosted public demo. Build: docker build -t signaldeck .
# Run:   docker run -p 8000:8000 -e SIGNALDECK_ALLOWED_HOSTS=localhost signaldeck
# Public demo mode is on by default here: adding sources, imports and replay are turned off.

# 1. Build the frontend.
FROM node:24-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# 2. Python runtime with the built frontend.
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SIGNALDECK_DATA=/data \
    SIGNALDECK_PUBLIC_DEMO=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY signaldeck/ signaldeck/
COPY knowledge/ knowledge/
COPY docs/metrics-*.json docs/
COPY --from=frontend /app/frontend/dist frontend/dist
RUN useradd --uid 10001 --no-create-home signaldeck && mkdir /data && chown signaldeck /data
USER signaldeck
EXPOSE 8000
# Hosts such as Render set PORT; locally it defaults to 8000.
CMD ["sh", "-c", "exec uvicorn signaldeck.app:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
