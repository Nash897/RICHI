FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Nothing here needs root.
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 10000

# PORT is injected by Render; 10000 is the local fallback.
# One worker -- free tier is 0.1 CPU / 512MB, a second worker just duplicates
# the cache. Threads cover the concurrent fetches a page load makes.
# 90s timeout covers the worst case (three sequential Socrata calls @15s)
# and stays under Render's 100s request limit.
# exec puts gunicorn at PID 1 so SIGTERM lands directly instead of waiting
# out a shutdown timeout on every redeploy.
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 8 --timeout 90 --graceful-timeout 20 --access-logfile - --error-logfile - app:app"]
