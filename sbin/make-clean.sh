#!/bin/bash
# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

# Exit immediately if a command exits with a non-zero status
set -euo pipefail

__dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${__dir}"/os-type.sh

if is_windows; then
  echo "[ERROR] Windows is not currently supported." >&2
  exit 1
fi

for __path in build dist .pytest_cache .mypy_cache .ruff_cache .hypothesis .benchmarks \
  htmlcov coverage.xml junit.xml .coverage "${VENV_DIR}"; do
  if [ -e "${__path}" ]; then
    echo "[INFO] Removing '${__path}'."
    rm -rf "${__path}"
  fi
done
find src tests -type d -name __pycache__ -prune -exec rm -rf {} +
