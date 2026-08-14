#!/bin/bash
# Docker-first launch gate. Builds may read configured image/package registries;
# test and image probes run with networking disabled and never start a neuron.

set -uo pipefail

readonly EXIT_STATIC=2
readonly EXIT_DEPENDENCIES=3
readonly EXIT_TESTS=4
readonly EXIT_IMAGE_MISSING=5
readonly EXIT_IMAGE_INVALID=6
readonly EXIT_USAGE=64

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
HERALD_IMAGE="${HERALD_IMAGE:-herald:local}"
HERALD_TEST_IMAGE="${HERALD_TEST_IMAGE:-herald:test-local}"
BUILD_IMAGES=true

usage() {
    cat <<'EOF'
Usage: scripts/audit_launch_readiness.sh [--no-build]

By default, deliberately build the dedicated test and runtime image targets.
Builds may contact configured registries; all test execution is networkless.
Use --no-build to validate already-cached images without any dependency fetch.

Exit codes: 0 pass, 2 static/config, 3 image build, 4 offline tests,
5 cached image missing, 6 image policy/import, 64 command usage.
EOF
}

case "${1:-}" in
    "") ;;
    --no-build) BUILD_IMAGES=false ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit "${EXIT_USAGE}" ;;
esac
[ "$#" -le 1 ] || { usage >&2; exit "${EXIT_USAGE}"; }

fail() {
    local code="$1"
    shift
    echo "[readiness] FAIL($code): $*" >&2
    exit "${code}"
}

echo "[readiness] static syntax and deployment model"
if ! find "${ROOT}" -type f -name '*.sh' -print0 | xargs -0 -n1 bash -n; then
    fail "${EXIT_STATIC}" "shell syntax validation failed"
fi
if ! "${PYTHON_BIN}" -c 'import ast,json,pathlib,sys
root=pathlib.Path(sys.argv[1])
for path in root.rglob("*.py"):
    ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
for path in root.rglob("*.json"):
    json.loads(path.read_text(encoding="utf-8"))
' "${ROOT}"; then
    fail "${EXIT_STATIC}" "Python or JSON parsing failed"
fi
if ! docker compose --project-directory "${ROOT}" -f "${ROOT}/docker-compose.yml" config --quiet; then
    fail "${EXIT_STATIC}" "Compose model is invalid"
fi

if ${BUILD_IMAGES}; then
    echo "[readiness] deliberate dependency/image build (registry access may occur)"
    if ! docker build --check "${ROOT}"; then
        fail "${EXIT_STATIC}" "Dockerfile static validation failed"
    fi
    if ! docker build --target test -t "${HERALD_TEST_IMAGE}" "${ROOT}"; then
        fail "${EXIT_DEPENDENCIES}" "dedicated test image build failed"
    fi
    if ! docker build --target runtime -t "${HERALD_IMAGE}" "${ROOT}"; then
        fail "${EXIT_DEPENDENCIES}" "runtime image build failed"
    fi
else
    echo "[readiness] using cached images (--no-build)"
fi

for required_image in "${HERALD_TEST_IMAGE}" "${HERALD_IMAGE}"; do
    if ! docker image inspect "${required_image}" >/dev/null 2>&1; then
        fail "${EXIT_IMAGE_MISSING}" "${required_image} is not cached; rerun without --no-build"
    fi
done

echo "[readiness] isolated offline tests (container network disabled)"
if ! docker run --rm --network none --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777 \
    --tmpfs /app/herald/cache:rw,noexec,nosuid,nodev,size=128m,uid=10001,gid=10001,mode=0700 \
    --tmpfs /home/herald/.bittensor:rw,noexec,nosuid,nodev,size=32m,uid=10001,gid=10001,mode=0700 \
    -e PYTHONDONTWRITEBYTECODE=1 \
    -e HERALD_PRODUCTION=false \
    -e HERALD_ALLOW_LOCAL_FETCH=false \
    -e WANDB_MODE=disabled \
    "${HERALD_TEST_IMAGE}" \
    -q -p no:cacheprovider --disable-socket --allow-unix-socket; then
    fail "${EXIT_TESTS}" "offline test suite failed"
fi

echo "[readiness] runtime image policy"
image_user="$(docker image inspect --format '{{.Config.User}}' "${HERALD_IMAGE}")"
image_entrypoint="$(docker image inspect --format '{{json .Config.Entrypoint}}' "${HERALD_IMAGE}")"
if [ -z "${image_user}" ] || [ "${image_user}" = "0" ] || [ "${image_user}" = "root" ]; then
    fail "${EXIT_IMAGE_INVALID}" "image must declare a non-root user"
fi
if [ "${image_entrypoint}" != '["/usr/local/bin/herald-entrypoint"]' ]; then
    fail "${EXIT_IMAGE_INVALID}" "unexpected image entrypoint: ${image_entrypoint}"
fi
if ! docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev,size=32m \
    --entrypoint python "${HERALD_IMAGE}" -c 'import herald; print(herald.__version__)'; then
    fail "${EXIT_IMAGE_INVALID}" "read-only, networkless image import failed"
fi

echo "[readiness] PASS: static checks, networkless tests, and runtime image policy succeeded"
exit 0
