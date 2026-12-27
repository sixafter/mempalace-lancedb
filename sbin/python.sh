#!/bin/bash
# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

# Sourced by make scripts that need the project interpreter. Sets __python to
# Homebrew's python@PYTHON_VERSION, or, where Homebrew is absent (CI), to the
# python3 on PATH, and fails unless it reports PYTHON_VERSION.

__python=""
if [ -x "$(command -v brew)" ]; then
  __brew_prefix="$(brew --prefix "python@${PYTHON_VERSION}" 2>/dev/null || true)"
  if [ -n "${__brew_prefix}" ] && [ -x "${__brew_prefix}/bin/python${PYTHON_VERSION}" ]; then
    __python="${__brew_prefix}/bin/python${PYTHON_VERSION}"
  fi
elif [ -x "$(command -v python3)" ]; then
  __python="$(command -v python3)"
fi

if [ -z "${__python}" ]; then
  echo "[ERROR] You MUST install python@${PYTHON_VERSION} using 'make deps' before running this command." >&2
  exit 1
fi

__python_version=$("${__python}" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
if [ "${PYTHON_VERSION}" != "${__python_version}" ]; then
  echo "[ERROR] The detected version of python is ${__python_version}. You MUST ensure the" >&2
  echo "[ERROR] expected python version ${PYTHON_VERSION} is installed before running this command." >&2
  exit 1
fi
