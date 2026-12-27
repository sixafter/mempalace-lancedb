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

if ! [ -x "$(command -v brew)" ]; then
  echo "[INFO] Installing Homebrew from https://brew.sh"
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
fi

brew update
# python@PYTHON_VERSION is the interpreter the venv and the mempalace tool run
# on; pipx holds standalone Python CLI tools; uv owns the mempalace tool
# environment the plugin is installed into.
brew install pyenv pipx uv "python@${PYTHON_VERSION}"

if is_macos && ! [ -x "$(command -v xcode-select)" ]; then
  echo "[ERROR] You MUST install Xcode and the Xcode command-line tools before running this command." >&2
  exit 1
fi

pipx ensurepath
echo "[INFO] Updating pipx-managed Python tools."
pipx upgrade-all

brew upgrade
