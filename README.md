# mempalace-lancedb

[![CI](https://github.com/sixafter/mempalace-lancedb/workflows/ci/badge.svg)](https://github.com/sixafter/mempalace-lancedb/actions)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue?style=flat-square)](LICENSE)
[![OpenSSF Baseline](https://www.bestpractices.dev/projects/18901/baseline)](https://www.bestpractices.dev/projects/18901)
[![Quality gate status](https://sonarcloud.io/api/project_badges/measure?project=six-after_mempalace-lancedb&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=six-after_mempalace-lancedb)
[![Security Rating](https://sonarcloud.io/api/project_badges/measure?project=six-after_mempalace-lancedb&metric=security_rating)](https://sonarcloud.io/summary/new_code?id=six-after_mempalace-lancedb)

A [LanceDB](https://lancedb.com) storage backend for [MemPalace](https://github.com/MemPalace/mempalace). MemPalace finds it through the `mempalace.backends` entry point as `lance`.

Vector search is exact cosine distance by default, with an [approximate mode](#approximate-search) for large palaces. Keyword search uses LanceDB's full-text index. Filters return the same rows as MemPalace's built-in backends.

[Benchmarks](https://github.com/sixafter/mempalace-lancedb/blob/main/BENCHMARKS.md) compare it with MemPalace's default Chroma backend at up to 1,000,000 drawers.

## Verify with Cosign

[Cosign](https://github.com/sigstore/cosign) is used to sign releases for integrity verification. Releases are signed keyless: the signer is this repository's release workflow at the release tag.

To verify the integrity of the release, follow these steps:

```sh
# Fetch the latest release tag from GitHub API (e.g., "v0.4.0")
TAG=$(curl -s https://api.github.com/repos/sixafter/mempalace-lancedb/releases/latest | jq -r .tag_name)

# Remove leading "v" for filenames (e.g., "v0.4.0" -> "0.4.0")
VERSION=${TAG#v}

# ---------------------------------------------------------------------
# Verify the checksums manifest using Sigstore bundles
# ---------------------------------------------------------------------

curl -LO "https://github.com/sixafter/mempalace-lancedb/releases/download/${TAG}/checksums.txt"
curl -LO "https://github.com/sixafter/mempalace-lancedb/releases/download/${TAG}/checksums.txt.sigstore.json"

# Verify the manifest was signed by the release workflow at this tag
cosign verify-blob \
  --certificate-identity "https://github.com/sixafter/mempalace-lancedb/.github/workflows/release.yaml@refs/tags/${TAG}" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  --bundle "checksums.txt.sigstore.json" \
  "checksums.txt"

# ---------------------------------------------------------------------
# Confirm local artifact integrity
# ---------------------------------------------------------------------

curl -LO "https://github.com/sixafter/mempalace-lancedb/releases/download/${TAG}/mempalace_lancedb-${VERSION}-py3-none-any.whl"
curl -LO "https://github.com/sixafter/mempalace-lancedb/releases/download/${TAG}/mempalace_lancedb-${VERSION}.tar.gz"

shasum -a 256 --ignore-missing -c checksums.txt

# ---------------------------------------------------------------------
# Verify build provenance
# ---------------------------------------------------------------------

gh attestation verify "mempalace_lancedb-${VERSION}-py3-none-any.whl" \
  --repo sixafter/mempalace-lancedb \
  --signer-workflow sixafter/mempalace-lancedb/.github/workflows/release.yaml
```

If valid, Cosign will output:

```shell
Verified OK
```

## Install

Install the backend into the same environment as MemPalace:

```sh
uv tool install --force mempalace --with mempalace-lancedb   # MemPalace installed with uv
pipx inject mempalace mempalace-lancedb                      # MemPalace installed with pipx
pip install mempalace-lancedb                                # MemPalace installed with pip
```

To upgrade MemPalace and the backend together:

```sh
uv tool upgrade mempalace                          # installed with uv
pipx upgrade --include-injected mempalace          # installed with pipx
pip install --upgrade mempalace mempalace-lancedb  # installed with pip
```

Restart any running MemPalace MCP server afterward. The first write to an existing palace after upgrading from 0.3.0 or earlier builds its new indexes, which took under a second for 1,000,000 drawers.

From a checkout, `make plugin` installs it into the uv tool environment in editable mode.

## Use

```sh
mempalace init --backend lance --yes ~/.config/mempalace/palace
```

The palace directory holds `mempalace_lancedb.json` (manifest), `mempalace_lancedb.lock` (writer lock) and `lancedb/` (one table per collection).

### Approximate search

An exact search reads every vector in its scope, so its time grows with the palace. To let broad searches of a large palace use an approximate index instead, set this in the environment of every process that uses the palace, including the MCP server:

```sh
export MEMPALACE_LANCE_SEARCH=approximate
```

- The index is built on the next write once a collection holds 100,000 records. It takes more disk space, and it slows writes slightly.
- Searches whose filter keeps less than half of the collection stay exact, as do searches with a filter that LanceDB cannot evaluate itself.
- Approximate results can miss a near match. This includes MemPalace's duplicate check, which uses the same search.
- Unset the variable to return to exact search. The index stays on disk, but it is not used.

## Develop

```sh
make deps install lint test fuzz
```

`make help` lists every target.

## License

[Apache 2.0](LICENSE). `tests/_backend_conformance.py` is vendored from MemPalace under its MIT License.
