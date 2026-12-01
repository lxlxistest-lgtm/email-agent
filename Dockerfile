# Both stages resolve to the requested buildx target architecture.
FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS dependencies
WORKDIR /build
COPY requirements.lock .
RUN python -m pip install --no-cache-dir --only-binary=:all: --prefix=/install -r requirements.lock

FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime
ARG APP_UID=1000
ARG APP_GID=1000
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DATABASE_URL=sqlite+aiosqlite:////data/email-agent.db \
    DATA_DIR=/data BACKUP_DIR=/data/backups TMPDIR=/data/tmp \
    MAIL_SYNC_ENABLED=false AI_WORKER_ENABLED=false DRY_RUN=true AUTO_MOVE_ENABLED=false
RUN groupadd --gid ${APP_GID} emailagent \
    && useradd --uid ${APP_UID} --gid ${APP_GID} --no-create-home --shell /usr/sbin/nologin emailagent \
    && mkdir -p /data/tmp /data/backups \
    && chown -R emailagent:emailagent /data
WORKDIR /app
COPY --from=dependencies /install /usr/local
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
COPY deploy/logging.json ./deploy/logging.json
COPY scripts/entrypoint.sh ./entrypoint.sh
RUN chmod -R a+rX /app && chmod 0555 /app/entrypoint.sh
USER emailagent:emailagent
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --retries=3 \
    CMD ["python", "-m", "app.ops.healthcheck"]
ENTRYPOINT ["/app/entrypoint.sh"]
