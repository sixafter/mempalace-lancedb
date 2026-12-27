# mempalace-lancedb

[![CI](https://github.com/sixafter/mempalace-lancedb/workflows/ci/badge.svg)](https://github.com/sixafter/mempalace-lancedb/actions)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue?style=flat-square)](LICENSE)

A [LanceDB](https://lancedb.com) storage backend for [MemPalace](https://github.com/MemPalace/mempalace). MemPalace finds it through the `mempalace.backends` entry point as `lance`.

Vector search is exact cosine distance with no approximate index. Keyword search uses LanceDB's full-text index. Filters return the same rows as MemPalace's built-in backends.

## Install

Install the backend into the same environment as MemPalace:

```sh
uv tool install --force mempalace --with mempalace-lancedb   # MemPalace installed with uv
pipx inject mempalace mempalace-lancedb                      # MemPalace installed with pipx
pip install mempalace-lancedb                                # MemPalace installed with pip
```

From a checkout, `make plugin` installs it into the uv tool environment in editable mode.

## Use

```sh
mempalace init --backend lance --yes ~/.config/mempalace/palace
```

The palace directory holds `mempalace_lancedb.json` (manifest), `mempalace_lancedb.lock` (writer lock) and `lancedb/` (one table per collection).

## Develop

```sh
make deps install lint test fuzz
```

`make help` lists every target.

## License

[Apache 2.0](LICENSE). `tests/_backend_conformance.py` is vendored from MemPalace under its MIT License.
