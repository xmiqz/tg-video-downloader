FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build
COPY requirements-server-build-lock.txt requirements-server-lock.txt ./
# pyaes only ships source; build it with the hash-pinned backend instead of
# letting pip resolve another build environment. All other dependencies use wheels.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --require-hashes --only-binary=:all: \
       -r requirements-server-build-lock.txt \
    && /opt/venv/bin/python -m pip install --require-hashes --no-build-isolation \
       --only-binary=:all: --no-binary=pyaes -r requirements-server-lock.txt \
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
COPY server_app.py server_auth.py server_config.py gui.py host.py \
     tg_video_dl.py wallpaper.py taskport.py docker-entrypoint.py LICENSE /app/
COPY telegram_login.py tvd_media.py tvd_search_filters.py tvd_download_errors.py tvd_resume.py tvd_integrity.py tvd_retry.py tvd_transfer.py tvd_download.py tvd_session.py tvd_scheduler.py tvd_accounts.py tvd_search.py tvd_messages.py tvd_storage.py tvd_reconcile.py tvd_files.py tvd_application.py tvd_persistence.py tvd_download_ui.py tvd_task_application.py tvd_job_application.py tvd_config.py tvd_models.py tvd_io.py /app/
COPY tvd_smb.py tvd_smb_registry.py tvd_smb_task_selection.py tvd_smb_delivery.py tvd_smb_task_delivery.py /app/
COPY tvd_control.py tvd_execution.py tvd_agent.py tvd_update.py /app/
COPY tvd_preview_dedup.py tvd_preview_thumbnail.py tvd_preview_draft.py tvd_task_summary.py tvd_item_media.py /app/
COPY web /app/web

WORKDIR /app
EXPOSE 8787
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz', timeout=3).read()"]

ENTRYPOINT ["python", "/app/docker-entrypoint.py"]
CMD ["python", "-m", "server_app", "--host", "0.0.0.0", "--port", "8787", "--data-dir", "/data"]
