#!/bin/bash
# Container entrypoint. A neuron needs only its operational hotkey plus public
# key material; the coldkey private key must never be present on the host.

set -euo pipefail
umask 077

WALLET_BASE="${WALLET_PATH:-/var/lib/herald/wallets}"
WALLET_NAME="${WALLET_NAME:-default}"
HOTKEY_NAME="${HOTKEY_NAME:-default}"

for identifier in "${WALLET_NAME}" "${HOTKEY_NAME}"; do
    if [[ ! "${identifier}" =~ ^[A-Za-z0-9_.-]+$ || "${identifier}" == *..* ]]; then
        echo "[entrypoint] ERROR: wallet and hotkey names may contain only letters, numbers, '.', '_' and '-'" >&2
        exit 64
    fi
done

WALLET_DIR="${WALLET_BASE}/${WALLET_NAME}"
HOTKEY_DIR="${WALLET_DIR}/hotkeys"
HOTKEY_TARGET="${HOTKEY_DIR}/${HOTKEY_NAME}"
mkdir -p "${HOTKEY_DIR}"

install_secret_file() {
    local source_path="$1"
    local target_path="$2"
    local mode="$3"
    local temporary

    if [ ! -r "${source_path}" ]; then
        echo "[entrypoint] ERROR: secret file is not readable: ${source_path}" >&2
        exit 66
    fi
    temporary="$(mktemp "${target_path}.tmp.XXXXXX")"
    trap 'rm -f "${temporary:-}"' RETURN
    install -m "${mode}" "${source_path}" "${temporary}"
    mv -f "${temporary}" "${target_path}"
    trap - RETURN
}

# Existing persistent wallet files take precedence. For first boot, Docker
# secrets are preferred; HOTKEY_DATA remains as a deprecated migration path.
if [ -s "${HOTKEY_TARGET}" ]; then
    echo "[entrypoint] Using existing hotkey: ${WALLET_NAME}/${HOTKEY_NAME}"
elif [ -n "${HOTKEY_FILE:-}" ]; then
    install_secret_file "${HOTKEY_FILE}" "${HOTKEY_TARGET}" 0600
    echo "[entrypoint] Installed hotkey from a mounted secret file"
elif [ -n "${HOTKEY_DATA:-}" ]; then
    echo "[entrypoint] WARNING: HOTKEY_DATA is deprecated; use HOTKEY_FILE or an existing wallet volume" >&2
    temporary="$(mktemp "${HOTKEY_TARGET}.tmp.XXXXXX")"
    trap 'rm -f "${temporary:-}"' EXIT
    printf '%s' "${HOTKEY_DATA}" | base64 -d > "${temporary}"
    chmod 0600 "${temporary}"
    mv -f "${temporary}" "${HOTKEY_TARGET}"
    trap - EXIT
else
    echo "[entrypoint] ERROR: no existing hotkey and no HOTKEY_FILE secret was provided" >&2
    echo "[entrypoint] Mount a wallet volume or use deploy/docker-compose.wallet-files.yml for first boot" >&2
    exit 78
fi

if [ ! -s "${HOTKEY_TARGET}" ]; then
    echo "[entrypoint] ERROR: installed hotkey is empty" >&2
    exit 65
fi
chmod 0600 "${HOTKEY_TARGET}"

if [ -n "${HOTKEYPUB_FILE:-}" ]; then
    install_secret_file "${HOTKEYPUB_FILE}" "${HOTKEY_TARGET}pub.txt" 0644
elif [ -n "${HOTKEYPUB_DATA:-}" ]; then
    printf '%s\n' "${HOTKEYPUB_DATA}" > "${HOTKEY_TARGET}pub.txt"
    chmod 0644 "${HOTKEY_TARGET}pub.txt"
fi

if [ -n "${COLDKEYPUB_FILE:-}" ]; then
    install_secret_file "${COLDKEYPUB_FILE}" "${WALLET_DIR}/coldkeypub.txt" 0644
elif [ -n "${COLDKEYPUB_DATA:-}" ]; then
    printf '%s\n' "${COLDKEYPUB_DATA}" > "${WALLET_DIR}/coldkeypub.txt"
    chmod 0644 "${WALLET_DIR}/coldkeypub.txt"
fi

unset HOTKEY_DATA HOTKEYPUB_DATA COLDKEYPUB_DATA

if [ -n "${AXON_EXTERNAL_IP:-}" ]; then
    set -- "$@" --axon.external_ip "${AXON_EXTERNAL_IP}"
fi
if [ -n "${AXON_EXTERNAL_PORT:-}" ]; then
    set -- "$@" --axon.external_port "${AXON_EXTERNAL_PORT}"
fi

echo "[entrypoint] Wallet ready at ${HOTKEY_TARGET}"
echo "[entrypoint] Starting: $*"
exec "$@"
