FROM node:22-slim AS page
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 KARBON_ENV=live TRUST_PROXY=1 KARBON_MEMORY=/data/memory.sqlite
RUN mkdir -p /data
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY karbon/ karbon/
COPY assets/ assets/
COPY data/karbon.duckdb data/karbon.duckdb
COPY --from=page /web/dist web/dist
CMD ["python", "-m", "karbon.main"]
