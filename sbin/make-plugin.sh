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

__root="$(cd "${__dir}/.." && pwd)"
# mempalace runs from its own uv tool environment, so the backend has to be
# installed there for the `mempalace.backends` entry point to be discovered.
# --with-editable keeps that environment pointed at this checkout, and pinning
# the interpreter keeps uv from downloading a Python of its own.
uv tool install --force --python "${__python}" mempalace --with-editable "${__root}"

echo "[INFO] Registered backends:"
"$(uv tool dir)/mempalace/bin/python" -I -c \
  'from mempalace.backends import available_backends; print(", ".join(available_backends()))'
