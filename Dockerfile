FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS dashboard
WORKDIR /ui
COPY admin-ui/package.json admin-ui/package-lock.json ./
RUN npm ci
COPY admin-ui/ ./
RUN npm run build

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS base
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
# The simulated provider behind /sim (the public demo) is the same code as the mock.
COPY mock_provider ./mock_provider
# Only the key seeding command runs in the container. The shell scripts are for the VM.
COPY scripts/__init__.py scripts/seed_key.py ./scripts/
COPY providers.yaml providers.prod.yaml ./
COPY --from=dashboard /ui/dist ./admin-ui/dist
# The short commit sha, set by CI. /v1/status and the build_info metric report it.
ARG GIT_SHA=dev
ENV GIT_SHA=$GIT_SHA
USER app
EXPOSE 8100
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://localhost:8100/health', timeout=2)"]
CMD ["uvicorn", "app.main:create_app", "--factory", "--no-access-log", "--no-proxy-headers", "--host", "0.0.0.0", "--port", "8100", "--timeout-graceful-shutdown", "10"]
