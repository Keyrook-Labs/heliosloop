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
    PORT=8000 \
    HELIOS_DB_PATH=/data/helios.db HELIOS_WEB_DIST=/app/web/dist HELIOS_AUDIO_DIR=/app/audio
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY server/ server/
COPY --from=web /web/dist web/dist
RUN python -m server.audio_gen /app/audio \
 && groupadd --system --gid 10001 helios \
 && useradd --system --uid 10001 --gid helios --home /app helios \
 && mkdir -p /data && chown -R helios:helios /data /app
# Platform persistent volumes (Render/Fly) mount as root: hand /data to uid 10001 before dropping privileges.
ENTRYPOINT ["/bin/sh", "-c", "if [ \"$(id -u)\" = 0 ]; then chown -R 10001:10001 /data && exec setpriv --reuid=10001 --regid=10001 --clear-groups \"$@\"; fi; exec \"$@\"", "entrypoint"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8000') + '/api/health', timeout=4)"]
# One worker on purpose: live call sessions and console fan-out are in-process state.
CMD ["/bin/sh", "-c", "exec uvicorn server.app:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
