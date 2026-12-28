# ---- web console build ----
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- runtime ----
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HELIOS_DB_PATH=/data/helios.db HELIOS_WEB_DIST=/app/web/dist HELIOS_AUDIO_DIR=/app/audio
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY server/ server/
COPY --from=web /web/dist web/dist
RUN python -m server.audio_gen /app/audio \
 && useradd --system --uid 10001 --home /app helios \
 && mkdir -p /data && chown -R helios:helios /data /app
USER helios
EXPOSE 8000
# One worker on purpose: live call sessions and console fan-out are in-process state.
CMD ["uvicorn", "server.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
