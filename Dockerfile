# syntax=docker/dockerfile:1@sha256:87999aa3d42bdc6bea60565083ee17e86d1f3339802f543c0d03998580f9cb89

ARG PYTHON_IMAGE=python:3.15-slim@sha256:65a65fc7b30b06cb6df4930fd4650697cb23f4c2698ab81fc87e4b031bc36928
# Keep the snapshot at least as recent as the Debian packages in PYTHON_IMAGE.
ARG DEBIAN_SNAPSHOT=20261110T000000Z
ARG FFMPEG_VERSION=7:7.1.5-0+deb13u1

FROM rust:1.100.0-trixie@sha256:e19840879045c951c905d0eaa9887f3439c62000e429963371b376bac8d38c31 AS video-builder
WORKDIR /build
COPY native/schematic-video/ ./
# Rebuild the worker on a source-layer cache miss, even when source mtimes are older.
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/usr/local/cargo/git \
    --mount=type=cache,target=/build/target,sharing=locked \
    cargo clean --locked --release -p squid-schematic-video \
    && cargo build --locked --release \
    && install -D target/release/squid-schematic-video /out/squid-schematic-video

# Flying Machine DB is AGPL-3.0. Any change to it must be published in this repository.
FROM rust:1.100.0-trixie@sha256:e19840879045c951c905d0eaa9887f3439c62000e429963371b376bac8d38c31 AS fmdb-builder
WORKDIR /build
ADD https://github.com/Glinte/fmdb.git#99cdf07f5b68da6b636f56883cb62642c5f17f9e ./
# Use the image's toolchain instead of downloading the one that the repository pins.
ENV RUSTUP_TOOLCHAIN=1.100.0
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    cargo build --locked --release -p fmdb-native \
    && install -D target/release/fmdb /out/bin/fmdb \
    && install -D -m 0644 -t /out/share/doc/fmdb LICENSE THIRD_PARTY_NOTICES.md

FROM ${PYTHON_IMAGE} AS builder

ARG DEBIAN_SNAPSHOT

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_NO_MANAGED_PYTHON=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

RUN sed -ri \
      "s|^URIs: http://deb.debian.org/debian$|URIs: https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}|; \
       s|^URIs: http://deb.debian.org/debian-security$|URIs: https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}|" \
      /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Check-Valid-Until=false update \
    && apt-get install -y --no-install-recommends \
      git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 /uv /usr/local/bin/uv

ARG WITH_SCHEMATICS=0
ARG WITH_OBSERVABILITY=1

# Workspace sources are only needed for the final, lock-validated sync.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    set -- --no-dev --no-editable; \
    if [ "$WITH_SCHEMATICS" = "1" ]; then set -- "$@" --extra schematics; fi; \
    if [ "$WITH_OBSERVABILITY" = "1" ]; then set -- "$@" --extra observability; fi; \
    printf '%s\n' "$@" > /tmp/uv-sync-args; \
    uv sync --frozen --no-install-workspace "$@"

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=packages,target=packages \
    xargs -a /tmp/uv-sync-args uv sync --locked

# typed-ffmpeg creates its package-local cache directory on first import.
RUN .venv/bin/python -c "import ffmpeg_core.common.cache"

FROM builder AS application
WORKDIR /source
# The app runs as another user, so a checkout made under a private umask must still be readable.
COPY --link --chmod=u=rwX,go=rX . .
# Validate shipped Fluent resources and generated binding manifests.
RUN /app/.venv/bin/squid-i18n check

FROM ${PYTHON_IMAGE} AS runtime-system

ARG DEBIAN_SNAPSHOT
RUN sed -ri \
      "s|^URIs: http://deb.debian.org/debian$|URIs: https://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}|; \
       s|^URIs: http://deb.debian.org/debian-security$|URIs: https://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}|" \
      /etc/apt/sources.list.d/debian.sources

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GIT_PYTHON_REFRESH=quiet \
    TMPDIR=/var/lib/app/tmp \
    XDG_CACHE_HOME=/var/lib/app/.cache \
    WGPU_BACKEND=vulkan

WORKDIR /app

ARG UID=10001
RUN adduser \
    --disabled-password \
    --gecos "" \
    --home "/nonexistent" \
    --shell "/sbin/nologin" \
    --no-create-home \
    --uid "${UID}" \
    appuser \
    && install -d -o appuser -g appuser -m 0750 /var/lib/app /var/lib/app/objects \
    && install -d -o appuser -g appuser -m 0700 /var/lib/app/.cache /var/lib/app/media-tmp /var/lib/app/tmp

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/readyz', timeout=5).read()" || exit 1

CMD ["python", "-m", "squid.api.app"]

FROM runtime-system AS runtime-base
COPY --link --from=builder /app/.venv /app/.venv
COPY --link --from=application /source/ /app/

ARG GIT_COMMIT_HASH=unknown
ENV SQUID_BUILD_COMMIT_HASH=$GIT_COMMIT_HASH \
    SQUID_OBSERVABILITY_RELEASE=$GIT_COMMIT_HASH
ARG GIT_COMMIT_MESSAGE="no message"
ENV SQUID_BUILD_COMMIT_MESSAGE=$GIT_COMMIT_MESSAGE

USER appuser

# Install OS packages before adding application layers or release metadata.
FROM runtime-system AS runtime-media

ARG FFMPEG_VERSION
RUN apt-get -o Acquire::Check-Valid-Until=false update \
    && apt-get install -y --no-install-recommends "ffmpeg=${FFMPEG_VERSION}" \
    && rm -rf /var/lib/apt/lists/* \
    && test "$(dpkg-query --showformat='${Version}' --show ffmpeg)" = "$FFMPEG_VERSION" \
    && /usr/bin/ffmpeg -version \
    && /usr/bin/ffprobe -version
COPY --link --from=builder /app/.venv /app/.venv
COPY --link --from=application /source/ /app/

ARG GIT_COMMIT_HASH=unknown
ENV SQUID_BUILD_COMMIT_HASH=$GIT_COMMIT_HASH \
    SQUID_OBSERVABILITY_RELEASE=$GIT_COMMIT_HASH
ARG GIT_COMMIT_MESSAGE="no message"
ENV SQUID_BUILD_COMMIT_MESSAGE=$GIT_COMMIT_MESSAGE

USER appuser

FROM runtime-system AS runtime-software-gpu

RUN apt-get -o Acquire::Check-Valid-Until=false update \
    && apt-get install -y --no-install-recommends libvulkan1 mesa-vulkan-drivers \
    && rm -rf /var/lib/apt/lists/*
COPY --link --from=builder /app/.venv /app/.venv
COPY --link --from=application /source/ /app/

ARG GIT_COMMIT_HASH=unknown
ENV SQUID_BUILD_COMMIT_HASH=$GIT_COMMIT_HASH \
    SQUID_OBSERVABILITY_RELEASE=$GIT_COMMIT_HASH
ARG GIT_COMMIT_MESSAGE="no message"
ENV SQUID_BUILD_COMMIT_MESSAGE=$GIT_COMMIT_MESSAGE

USER appuser

FROM runtime-system AS runtime-media-software-gpu

ARG FFMPEG_VERSION
RUN apt-get -o Acquire::Check-Valid-Until=false update \
    && apt-get install -y --no-install-recommends \
      "ffmpeg=${FFMPEG_VERSION}" \
      libvulkan1 \
      mesa-vulkan-drivers \
    && rm -rf /var/lib/apt/lists/* \
    && test "$(dpkg-query --showformat='${Version}' --show ffmpeg)" = "$FFMPEG_VERSION" \
    && /usr/bin/ffmpeg -version \
    && /usr/bin/ffprobe -version
COPY --link --from=builder /app/.venv /app/.venv
COPY --link --from=application /source/ /app/

ARG GIT_COMMIT_HASH=unknown
ENV SQUID_BUILD_COMMIT_HASH=$GIT_COMMIT_HASH \
    SQUID_OBSERVABILITY_RELEASE=$GIT_COMMIT_HASH
ARG GIT_COMMIT_MESSAGE="no message"
ENV SQUID_BUILD_COMMIT_MESSAGE=$GIT_COMMIT_MESSAGE

USER appuser

FROM runtime-media-software-gpu AS runtime-video
COPY --link --from=video-builder /out/squid-schematic-video /usr/local/bin/squid-schematic-video
COPY --link --from=fmdb-builder /out/ /usr/local/

# Preserve the base image as the default target for local `docker build` callers.
FROM runtime-base AS runtime
