#!/bin/bash
# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

# Sourced by every make script that runs inside the project virtual
# environment. Refuses Windows, then activates VENV_DIR, failing when the venv
# has not been built yet.

__dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${__dir}"/os-type.sh

if is_windows; then
  echo "[ERROR] Windows is not currently supported." >&2
  exit 1
fi

if [ ! -d "${VENV_DIR}" ]; then
  echo "[ERROR] You MUST run 'make install' before running this command." >&2
  exit 1
fi

if [ -z "${VIRTUAL_ENV:-}" ]; then
  # shellcheck disable=SC1091
  source "${VENV_DIR}/bin/activate"
fi
