# syntax=docker/dockerfile:1.7
ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    VIRTUAL_ENV=/app/.venv \
    PATH=/app/.venv/bin:$PATH \
    TELEGRAM_MCP_STATE_ROOT=/var/lib/telegram-mcp

COPY --from=uv /uv /uvx /bin/

RUN echo 'pip==26.3.1 --hash=sha256:5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb' | uv pip install --system --require-hashes --only-binary :all: -r -

# Security updates published after the pinned Bookworm image.
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
        && apt-get -o APT::Update::Error-Mode=any update \
        && DEBIAN_FRONTEND=noninteractive apt-get install -y --only-upgrade --no-install-recommends \
        bsdutils=1:2.38.1-5+deb12u4 \
        libc6=2.36-9+deb12u15 \
        libsmartcols1=2.38.1-5+deb12u4 \
        util-linux-extra=2.38.1-5+deb12u4 \
        util-linux=2.38.1-5+deb12u4 \
        libc-bin=2.36-9+deb12u15 \
        libpam0g=1.5.2-6+deb12u3 \
        libpam-modules-bin=1.5.2-6+deb12u3 \
        libpam-modules=1.5.2-6+deb12u3 \
        mount=2.38.1-5+deb12u4 \
        libpam-runtime=1.5.2-6+deb12u3 \
        libblkid1=2.38.1-5+deb12u4 \
        libmount1=2.38.1-5+deb12u4 \
        libuuid1=2.38.1-5+deb12u4 \
        libzstd1=1.5.4+dfsg2-5+deb12u1 \
        zlib1g=1:1.2.13.dfsg-1+deb12u1 \
        && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 telegram-core \
    && useradd --uid 10001 --gid 10001 --create-home --home-dir /home/telegram-core telegram-core \
    && mkdir -p /app /var/lib/telegram-mcp \
    && chown -R telegram-core:telegram-core /app /var/lib/telegram-mcp

WORKDIR /app
COPY --chown=telegram-core:telegram-core pyproject.toml build.lock uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project

COPY --chown=telegram-core:telegram-core src ./src
RUN --mount=type=tmpfs,target=/tmp uv venv /tmp/build && \
    uv pip install --python /tmp/build/bin/python --only-binary :all: --require-hashes -r build.lock && \
    /tmp/build/bin/python -m hatchling build -t wheel -d /tmp/wheels && \
    uv pip install --no-deps --no-index /tmp/wheels/*.whl

USER 10001:10001
ENTRYPOINT ["telegram-core"]
CMD ["doctor"]

FROM base AS test
USER root
RUN uv sync --frozen --group dev --inexact --no-install-project
COPY --chown=telegram-core:telegram-core tests ./tests
USER 10001:10001
RUN --network=none --mount=type=tmpfs,target=/tmp PYTHONPATH=/app/tests pytest -q -p no:cacheprovider

FROM base AS runtime
