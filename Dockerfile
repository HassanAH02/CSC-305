# Web version of the Smart University Resource Optimizer.
#
#   docker compose up -d          # app + PostgreSQL, see docker-compose.yml
#   docker build -t smart-university . && docker run -p 8000:8000 -v suro-data:/data smart-university
#
# Without SURO_DB_URL the app keeps its SQLite database in the /data volume.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/data \
    SURO_DB_PATH=/data/university.db \
    SURO_HOST=0.0.0.0 \
    SURO_PORT=8000

WORKDIR /srv/app
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install ".[web,postgres]" \
    && useradd --create-home --home-dir /data --uid 10001 suro \
    && chown suro:suro /data

USER suro
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/', timeout=4); sys.exit(0)" || exit 1

CMD ["smart-university-optimizer", "--web", "--threads", "16"]
