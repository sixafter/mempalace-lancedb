# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

SHELL := /bin/bash
.DEFAULT: ;: do nothing

# Python and virtual environment settings. PYTHON_VERSION is the major.minor
# release of Homebrew's python@<version> the venv is built from; it MUST stay
# on a release that both mempalace and lancedb publish wheels for. The patch
# release is whatever Homebrew currently ships.
export PYTHON_VERSION=3.14
export VENV_DIR=env

.PHONY: all
all: help

.PHONY: deps
deps: ## Install or update the operating system and Python tool dependencies
	@sbin/make-deps.sh

.PHONY: venv
venv: ## Build the Python virtual environment
	@sbin/make-venv.sh

.PHONY: install
install: venv ## Install the package and its development dependencies into the venv
	@sbin/make-install.sh

.PHONY: lock
lock: ## Upgrade uv.lock to the newest versions pyproject.toml allows
	@sbin/make-lock.sh

.PHONY: plugin
plugin: ## Install this backend into the uv-managed mempalace tool (editable)
	@sbin/make-plugin.sh

.PHONY: test
test: ## Execute unit and conformance tests
	@sbin/make-test.sh

.PHONY: fuzz
fuzz: ## Execute property-based (Hypothesis) tests
	@sbin/make-fuzz.sh

.PHONY: bench
bench: ## Execute benchmark tests
	@sbin/make-bench.sh

.PHONY: cover
cover: ## Generate a code coverage report
	@sbin/make-cover.sh

.PHONY: analyze
analyze: ## Generate the coverage and test reports consumed by SonarQube
	@sbin/make-analyze.sh

.PHONY: fmt
fmt: ## Format the source
	@sbin/make-fmt.sh

.PHONY: lint
lint: ## Lint and type-check the source
	@sbin/make-lint.sh

.PHONY: vuln
vuln: ## Check dependencies for known vulnerabilities
	@sbin/make-vuln.sh

.PHONY: reset
reset: ## Move the MemPalace config aside and create an empty lance palace (CONFIRM=yes)
	@sbin/make-reset.sh

.PHONY: clean
clean: ## Remove build output, caches, and the Python virtual environment
	@sbin/make-clean.sh

.PHONY: help
help: ## Display this help screen
	@grep -h -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-30s\033[0m %s\n", $$1, $$2}' | sort

# %: - rule which match any task name;  @: - empty recipe = do nothing
%:
	@:
