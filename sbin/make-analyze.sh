#!/bin/bash
# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

# Exit immediately if a command exits with a non-zero status
set -euo pipefail

__dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${__dir}"/venv.sh

# coverage.xml and junit.xml are the report paths sonar-project.properties reads.
python -m pytest -m "not benchmark" tests \
  --cov=mempalace_lancedb --cov-report=xml:coverage.xml --junitxml=junit.xml
