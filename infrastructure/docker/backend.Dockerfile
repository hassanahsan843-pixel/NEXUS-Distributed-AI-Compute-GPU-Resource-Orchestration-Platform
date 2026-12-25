# One image for api, scheduler and worker. Build context: backend/
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca AS build
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PROJECT_ENVIRONMENT=/opt/nexus UV_PYTHON=/usr/local/bin/python3.13 UV_HTTP_TIMEOUT=120
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync -q --locked --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync -q --locked --no-dev --no-editable

FROM python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017
ARG VERSION=dev REVISION=unknown
LABEL org.opencontainers.image.title=nexus-backend org.opencontainers.image.version=$VERSION org.opencontainers.image.revision=$REVISION
# No build tools in the final image. pip also bundles packages with known vulnerabilities.
RUN rm -rf /usr/local/lib/python3.13/site-packages/* /usr/local/lib/python3.13/ensurepip /usr/local/bin/pip*
COPY --from=build /opt/nexus /opt/nexus
# A volume with the agent CA takes its owner from this folder.
RUN install -d -o 10001 -g 10001 -m 0750 /var/lib/nexus/ca && install -d -o 10001 -g 10001 -m 0755 /var/lib/nexus/trust
# GRPC_VERBOSITY: the C part of gRPC would write lines into the log that are not JSON.
ENV PATH=/opt/nexus/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GRPC_VERBOSITY=NONE NEXUS_HOST=0.0.0.0 NEXUS_PORT=8000
USER 10001:10001
EXPOSE 8000 8002 8003
HEALTHCHECK --interval=10s --timeout=4s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
CMD ["python", "-m", "nexus.main_api"]
