# The web console: static files and the way to the API. Build context: frontend/
FROM node:26-bookworm-slim@sha256:91800df00693b328158b9ed5ed77eb28d63afdba500fed37789eed57dc17e214 AS build
WORKDIR /src
COPY package.json package-lock.json .npmrc ./
RUN --mount=type=cache,target=/root/.npm npm ci --loglevel=error
COPY . .
RUN npm run --silent build

FROM nginxinc/nginx-unprivileged:1.31-alpine-slim@sha256:a8cb0f33d51fa107c96fd2bd3a71aaf564ec131e9d2bdf8700944f0ed8b170d7
ARG VERSION=dev REVISION=unknown
LABEL org.opencontainers.image.title=nexus-console org.opencontainers.image.version=$VERSION org.opencontainers.image.revision=$REVISION
# The base is rebuilt less often than Alpine publishes security fixes.
USER root
RUN apk upgrade --no-cache --quiet
COPY nginx/nginx.conf /etc/nginx/nginx.conf
COPY nginx/console.conf.template /etc/nginx/templates/
COPY --from=build /src/dist /usr/share/nginx/html
# The start script fills in the address of the API and the name servers. /tmp is the only place it may write to.
ENV NEXUS_API_UPSTREAM=api:8000 NGINX_ENVSUBST_OUTPUT_DIR=/tmp NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 NGINX_ENTRYPOINT_QUIET_LOGS=1
USER 101:101
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=4s --start-period=5s --retries=3 CMD ["wget", "-qO/dev/null", "http://127.0.0.1:8080/healthz"]
