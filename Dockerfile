FROM node:24-alpine AS dashboard
WORKDIR /ui
COPY admin-ui/package.json admin-ui/package-lock.json ./
RUN npm ci
COPY admin-ui/ ./
RUN npm run build

FROM python:3.13-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* \
  && useradd --create-home --uid 10001 app
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip uninstall -y pip

FROM base AS mock
COPY mock_provider ./mock_provider
USER app
EXPOSE 9000
CMD ["uvicorn", "mock_provider.app:create_mock_app", "--factory", "--host", "0.0.0.0", "--port", "9000"]

FROM base AS gateway
COPY app ./app
COPY scripts ./scripts
COPY providers.yaml providers.prod.yaml ./
COPY --from=dashboard /ui/dist ./admin-ui/dist
USER app
EXPOSE 8100
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://localhost:8100/health', timeout=2)"]
CMD ["uvicorn", "app.main:create_app", "--factory", "--no-access-log", "--no-proxy-headers", "--host", "0.0.0.0", "--port", "8100", "--timeout-graceful-shutdown", "10"]
