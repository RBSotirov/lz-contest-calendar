FROM python:3.12-slim AS base

# python:3.12-slim normally ships without zoneinfo data; install tzdata only when it is missing.
RUN test -e /usr/share/zoneinfo/Europe/Sofia \
    || (apt-get update \
        && apt-get install -y --no-install-recommends tzdata \
        && rm -rf /var/lib/apt/lists/*)

RUN useradd --uid 1000 --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data/public /data/cache \
    && chown -R app:app /data

WORKDIR /app

# templates/, i18n/ and data/ sit beside src/, not inside the package: the project is not installed as a
# wheel, lzcc is imported from the source tree via PYTHONPATH.
ENV PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OUTPUT_DIR=/data/public \
    CACHE_DIR=/data/cache \
    PORT=8090 \
    TZ=Europe/Sofia

COPY requirements.txt /app/
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements.txt

# One COPY per directory: a multi-source COPY would flatten them into /app.
COPY src/ /app/src/
COPY templates/ /app/templates/
COPY i18n/ /app/i18n/
COPY data/ /app/data/
COPY LICENSE /app/


FROM base AS test

COPY requirements-dev.txt /app/
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements-dev.txt

COPY . /app
ENV RUFF_CACHE_DIR=/tmp/ruff-cache

USER app
CMD ["python", "-m", "pytest", "-p", "no:cacheprovider"]


FROM base AS runtime

EXPOSE 8090

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/healthz', timeout=5)"

USER app
CMD ["python", "-m", "lzcc.main"]
