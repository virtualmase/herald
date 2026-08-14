# Refresh this official-image digest deliberately during dependency upgrades.
ARG PYTHON_IMAGE=python:3.11-slim-bookworm@sha256:2e32f7d302adc1c37428355c1e646897c0c53f4fd60b6a551245fb90ee129f91

FROM ${PYTHON_IMAGE} AS builder

WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ libssl-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/herald-venv
ENV PATH=/opt/herald-venv/bin:$PATH \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.txt pyproject.toml setup.py README.md ./
COPY herald/ herald/
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip install --no-cache-dir --no-build-isolation .

FROM ${PYTHON_IMAGE} AS runtime-base

ARG HERALD_VERSION=0.2.0
LABEL org.opencontainers.image.title="Herald Subnet" \
      org.opencontainers.image.version="$HERALD_VERSION"

ENV PATH=/opt/herald-venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/herald \
    WALLET_PATH=/var/lib/herald/wallets \
    BT_WALLET_PATH=/var/lib/herald/wallets \
    XDG_CACHE_HOME=/var/lib/herald/cache \
    DISABLE_AUTO_UPDATE=true

RUN groupadd --gid 10001 herald \
    && useradd --uid 10001 --gid herald --create-home --shell /usr/sbin/nologin herald \
    && mkdir -p /app/herald/cache /home/herald/.bittensor/wallets \
        /var/lib/herald/wallets /var/lib/herald/data /var/lib/herald/runtime \
    && chown -R herald:herald /app /var/lib/herald /home/herald

COPY --from=builder /opt/herald-venv /opt/herald-venv
WORKDIR /app
COPY --chown=herald:herald herald/ herald/
COPY --chown=herald:herald neurons/ neurons/
COPY --chown=herald:herald core/ core/
COPY --chown=herald:herald entrypoint.sh /usr/local/bin/herald-entrypoint
COPY --chown=herald:herald deploy/healthcheck.py /usr/local/bin/herald-healthcheck
RUN chmod 0555 /usr/local/bin/herald-entrypoint /usr/local/bin/herald-healthcheck

USER herald:herald

FROM runtime-base AS test

USER root
COPY requirements-test.txt pytest.ini ./
COPY --chown=herald:herald tests/ tests/
RUN python -m pip install --no-cache-dir -r requirements-test.txt
USER herald:herald
ENTRYPOINT ["python", "-m", "pytest"]
CMD ["-q", "-p", "no:cacheprovider", "--disable-socket", "--allow-unix-socket"]

FROM runtime-base AS runtime

ENTRYPOINT ["/usr/local/bin/herald-entrypoint"]
