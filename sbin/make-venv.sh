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

if [ -d "${VENV_DIR}" ]; then
  echo "[INFO] Python virtual environment '${VENV_DIR}' already exists."
  exit 0
fi

source "${__dir}"/python.sh

echo "[INFO] Creating Python ${PYTHON_VERSION} virtual environment in '${VENV_DIR}' from ${__python}."
"${__python}" -m venv "${VENV_DIR}"
