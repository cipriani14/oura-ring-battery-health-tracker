# Slim Python 3.11 image (multi-arch: ARM64 for Raspberry Pi, x86_64 for Unraid/NAS)
FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app/ ./app/
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Run as an unprivileged user; /data holds the SQLite DB and the generated encryption key.
RUN groupadd --system --gid 10001 oura \
    && useradd --system --uid 10001 --gid oura --home-dir /app --shell /usr/sbin/nologin oura \
    && mkdir -p /data \
    && chown oura:oura /data \
    && chmod 0755 /usr/local/bin/docker-entrypoint.sh

# The entrypoint starts as root only to fix /data ownership, then runs the app as "oura".
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=5).status == 200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
