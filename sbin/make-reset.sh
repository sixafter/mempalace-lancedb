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

# MEMPALACE_HOME is the MemPalace config directory; the palace lives in its
# palace/ subdirectory. Nothing is deleted: the old directory is moved aside.
__home="${MEMPALACE_HOME:-${HOME}/.config/mempalace}"
__palace="${__home}/palace"

if [ "${CONFIRM:-}" != "yes" ]; then
  echo "[ERROR] This moves '${__home}' aside and creates an empty lance palace." >&2
  echo "[ERROR] You MUST run 'make reset CONFIRM=yes' to proceed." >&2
  exit 1
fi

if ! [ -x "$(command -v mempalace)" ]; then
  echo "[ERROR] You MUST run 'make plugin' before running this command." >&2
  exit 1
fi

if ! __backends="$("$(uv tool dir)/mempalace/bin/python" -I -c \
  'from mempalace.backends import available_backends; print(" ".join(available_backends()))')" \
  || [[ " ${__backends} " != *" lance "* ]]; then
  echo "[ERROR] The lance backend is not registered. You MUST run 'make plugin' first." >&2
  exit 1
fi

if [ -e "${__home}" ]; then
  __backup="${__home}.bak-$(date -u +%Y%m%dT%H%M%SZ)"
  echo "[INFO] Moving '${__home}' to '${__backup}'."
  mv "${__home}" "${__backup}"
fi

# The move and init run back to back so a hook that fires in between has the
# smallest possible window to recreate a palace on the default backend.
mkdir -p "${__palace}"
# init asks whether to mine the palace directory itself; the answer is no.
printf 'n\n' | MEMPALACE_CONFIG_DIR="${__home}" \
  mempalace --palace "${__palace}" init --backend lance --yes --no-llm "${__palace}"

echo "[INFO] Palace contents:"
ls -la "${__palace}"
echo "[WARNING] Reconnect the mempalace MCP server (/mcp) so it opens the new palace." >&2
