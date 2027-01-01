FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build
COPY requirements/server-build-lock.txt requirements/server-lock.txt ./
# pyaes only ships source; build it with the hash-pinned backend instead of
# letting pip resolve another build environment. All other dependencies use wheels.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --require-hashes --only-binary=:all: \
       -r server-build-lock.txt \
    && /opt/venv/bin/python -m pip install --require-hashes --no-build-isolation \
       --only-binary=:all: --no-binary=pyaes -r server-lock.txt \
    && /opt/venv/bin/python -m pip uninstall --yes setuptools \
    && /opt/venv/bin/python -m pip check

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH="/opt/venv/bin:${PATH}" \
    HOME=/data \
    TGDL_DATA_DIR=/data

# CI supplies the release stamp. Manual builds identify the 3.2 development API.
ARG TGDL_VERSION=v3.2.0-dev
ARG TGDL_BUILD=dev
ENV TGDL_VERSION="${TGDL_VERSION}" \
    TGDL_BUILD="${TGDL_BUILD}"

RUN groupadd --gid 10001 tgdl \
    && useradd --uid 10001 --gid 10001 --home-dir /data --no-create-home \
       --shell /usr/sbin/nologin tgdl \
    && mkdir -p /app /data /tmp \
    && chown 10001:10001 /data

COPY --from=builder /opt/venv /opt/venv
COPY src/server_app.py src/server_auth.py src/server_config.py src/gui.py src/host.py \
     src/tg_video_dl.py src/wallpaper.py src/taskport.py src/docker-entrypoint.py LICENSE /app/
COPY src/telegram_login.py src/tvd_media.py src/tvd_search_filters.py src/tvd_download_errors.py src/tvd_resume.py src/tvd_integrity.py src/tvd_retry.py src/tvd_transfer.py src/tvd_download.py src/tvd_session.py src/tvd_scheduler.py src/tvd_accounts.py src/tvd_search.py src/tvd_messages.py src/tvd_storage.py src/tvd_reconcile.py src/tvd_files.py src/tvd_application.py src/tvd_persistence.py src/tvd_download_ui.py src/tvd_task_application.py src/tvd_job_application.py src/tvd_config.py src/tvd_models.py src/tvd_io.py /app/
COPY src/tvd_smb.py src/tvd_smb_registry.py src/tvd_smb_task_selection.py src/tvd_smb_delivery.py src/tvd_smb_task_delivery.py /app/
COPY src/tvd_control.py src/tvd_execution.py src/tvd_agent.py src/tvd_agent_jobs.py src/tvd_tui_locale.py src/tvd_update.py /app/
COPY src/tvd_preview_dedup.py src/tvd_preview_thumbnail.py src/tvd_preview_draft.py src/tvd_task_summary.py src/tvd_item_media.py /app/
COPY web /app/web

WORKDIR /app
EXPOSE 8787
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz', timeout=3).read()"]

ENTRYPOINT ["python", "/app/docker-entrypoint.py"]
CMD ["python", "-m", "server_app", "--host", "0.0.0.0", "--port", "8787", "--data-dir", "/data"]
