FROM python:3.12-slim

# python:3.12-slim normally ships without zoneinfo data; install tzdata only when it is missing.
RUN test -e /usr/share/zoneinfo/Europe/Sofia \
    || (apt-get update \
        && apt-get install -y --no-install-recommends tzdata \
        && rm -rf /var/lib/apt/lists/*)

WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir ".[test]"

RUN useradd --uid 1000 --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data/public /data/cache \
    && chown -R app:app /data

# templates/ and i18n/ sit beside src/, not inside the package, so the wheel installed above lacks
# them: import lzcc from the source tree (PYTHONPATH precedes site-packages).
ENV PYTHONPATH=/app/src \
    OUTPUT_DIR=/data/public \
    CACHE_DIR=/data/cache \
    PORT=8090 \
    TZ=Europe/Sofia

EXPOSE 8090

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/healthz', timeout=5)"

USER app
CMD ["python", "-m", "lzcc.main"]
