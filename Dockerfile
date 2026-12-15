# The marathon plan as one container. Data lives on a persistent disk mounted at /data.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAN_DB_PATH=/data/plan.sqlite3 \
    COACH_TOKEN_DIR=/data/tokens \
    PORT=8080

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py runs.py ./
COPY coach ./coach
COPY deploy/start.sh /usr/local/bin/start
RUN useradd --system --uid 10001 --home-dir /app runner && chmod 755 /usr/local/bin/start && mkdir -p /data

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=4)"
# start fixes ownership of the mounted disk (hosts often mount it as root), then runs the app as `runner`.
CMD ["start"]
