FROM node:25-bookworm-slim AS sandbox
WORKDIR /sandbox
COPY sandbox/package.json sandbox/package-lock.json ./
RUN npm ci --omit=dev

FROM python:3.13-slim-bookworm
COPY --from=sandbox /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 libatomic1 \
    && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir -r requirements.txt
COPY taskmesh taskmesh
COPY sandbox/runner.mjs sandbox/package.json sandbox/
COPY --from=sandbox /sandbox/node_modules sandbox/node_modules
RUN useradd --uid 10001 taskmesh && mkdir /data && chown taskmesh /data
USER taskmesh
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TASKMESH_DB=/data/taskmesh.db
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"]
CMD ["python", "-m", "taskmesh", "serve", "--host", "0.0.0.0"]
