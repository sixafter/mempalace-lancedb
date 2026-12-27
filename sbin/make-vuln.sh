#!/bin/bash
# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

# Exit immediately if a command exits with a non-zero status
set -euo pipefail

__dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${__dir}"/venv.sh

# The audit covers exactly the pinned, hashed versions in uv.lock.
__requirements="$(mktemp)"
trap 'rm -f "${__requirements}"' EXIT
uv export --locked --extra dev --no-emit-project --format requirements-txt --quiet \
  --output-file "${__requirements}"
python -m pip_audit --disable-pip --require-hashes --requirement "${__requirements}"
