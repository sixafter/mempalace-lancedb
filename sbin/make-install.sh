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

if ! [ -x "$(command -v uv)" ]; then
  echo "[ERROR] You MUST run 'make deps' before running this command." >&2
  exit 1
fi

source "${__dir}"/python.sh

# uv MUST use the interpreter found above and never download one of its own.
export UV_PYTHON_DOWNLOADS=never

# The venv is synced to uv.lock exactly; --locked fails when pyproject.toml has
# changed without 'make lock'.
UV_PROJECT_ENVIRONMENT="${VENV_DIR}" uv sync --locked --extra dev --python "${__python}"
