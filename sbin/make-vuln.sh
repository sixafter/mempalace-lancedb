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
# chromadb and orjson are required only because mempalace requires chromadb.
# These advisories have no fixed release, and every one is in code a palace
# never runs: chromadb's server and its authentication and authorization
# providers, and orjson, which only chromadb's HTTP client and server import.
# Remove each entry once a fixed release ships.
python -m pip_audit --disable-pip --require-hashes --requirement "${__requirements}" \
  --ignore-vuln PYSEC-2026-311 \
  --ignore-vuln PYSEC-2026-3813 \
  --ignore-vuln PYSEC-2026-3814 \
  --ignore-vuln PYSEC-2026-3815 \
  --ignore-vuln PYSEC-2026-4403 \
  --ignore-vuln PYSEC-2026-4404 \
  --ignore-vuln PYSEC-2026-4405 \
  --ignore-vuln PYSEC-2026-4406
