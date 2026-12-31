#!/usr/bin/env bash
set -euo pipefail
umask 077

here=$(cd -- "$(dirname -- "$0")" && pwd)
wheel_dir=$(cd -- "${1:?Supply the signed-off wheel directory}" && pwd)
python=$(command -v "${PYTHON:-python3}")
target=$(mktemp -d)
trap 'rm -r -- "$target"' EXIT

(cd "$wheel_dir" && sha256sum --strict -c SHA256SUMS)
"$python" -m pip --disable-pip-version-check install --no-index --no-deps --no-compile --target "$target" \
    "$wheel_dir"/onesell_checkout_{tbank,yandex_delivery}-0.1.1-py3-none-any.whl
export PYTHONPATH="$target:$here"
unshare -Urn bash -c 'ip link set lo up && exec "$@"' -- "$python" -m pytest -q -p no:cacheprovider "$here/test_http_wheels.py"
