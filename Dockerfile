FROM python:3.12-slim

WORKDIR /app

# Create a non-root user and ensure data directory exists
RUN useradd -m -u 1000 edb && mkdir -p /data && chown edb:edb /data

COPY pyproject.toml .
COPY src/ src/

RUN pip install --no-cache-dir .

EXPOSE 8000

ENV EDB_DB_PATH=/data/edb.db
ENV EDB_API_HOST=0.0.0.0
ENV EDB_API_PORT=8000

USER edb
VOLUME /data

# In Python: the slim image has no curl. urlopen() raises for a 4xx, a 5xx or no answer.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python", "-c", "import os, urllib.request as u; u.urlopen('http://127.0.0.1:' + os.environ['EDB_API_PORT'] + '/health', timeout=4)"]

CMD ["edb", "serve"]
