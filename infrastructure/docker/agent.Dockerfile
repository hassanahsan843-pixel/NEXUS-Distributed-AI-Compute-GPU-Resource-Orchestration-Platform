# The agent on every GPU machine. Build context: worker/. The NVIDIA library comes from the host.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca AS build
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PROJECT_ENVIRONMENT=/opt/nexus UV_PYTHON=/usr/local/bin/python3.13 UV_HTTP_TIMEOUT=120
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync -q --locked --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync -q --locked --no-dev --no-editable

FROM python:3.15-slim-bookworm@sha256:d774b04182cb28e408cc2857045ca7de23fcd4e813e901ea7c7038c0f43c8017
ARG VERSION=dev REVISION=unknown
LABEL org.opencontainers.image.title=nexus-agent org.opencontainers.image.version=$VERSION org.opencontainers.image.revision=$REVISION
RUN rm -rf /usr/local/lib/python3.13/site-packages/* /usr/local/lib/python3.13/ensurepip /usr/local/bin/pip*
COPY --from=build /opt/nexus /opt/nexus
# Another user than the backend, so that it cannot read the key of the agent CA even by mistake.
RUN install -d -o 10002 -g 10002 -m 0700 /var/lib/nexus-agent
# GRPC_VERBOSITY: the C part of gRPC would write lines into the log that are not JSON.
ENV PATH=/opt/nexus/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GRPC_VERBOSITY=NONE
USER 10002:10002
VOLUME /var/lib/nexus-agent
HEALTHCHECK --interval=10s --timeout=5s --start-period=60s --retries=3 CMD ["python", "-m", "nexus_agent", "--alive"]
CMD ["python", "-m", "nexus_agent"]
