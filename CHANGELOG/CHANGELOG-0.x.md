# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Date format: `YYYY-MM-DD`

---
## [Unreleased]

### Added
### Changed
### Deprecated
### Removed
### Fixed
### Security

---
## [0.4.0] - 2026-12-31

### Added
- **feature:** Optional approximate vector search for large palaces. Set `MEMPALACE_LANCE_SEARCH=approximate` to turn it on.
- **debt:** Benchmarks against the Chroma backend, in `BENCHMARKS.md`.
- **debt:** Upgrade instructions in the README.
### Changed
- **feature:** Faster id lookups, small-wing searches and single writes on large palaces. Existing palaces are indexed on the next write.
- **feature:** Faster facet counts and recent-drawer reads.
- **feature:** Large palaces compact less often during small writes.
### Deprecated
### Removed
### Fixed
### Security

---
## [0.3.0] - 2026-12-30

### Added
- **debt:** The README shows the project's OpenSSF Baseline badge.
- **debt:** The README documents how to verify a release and its signer.
- **debt:** The README shows the SonarQube Cloud quality gate and security rating badges.
### Changed
- **debt:** `tmp/` is ignored.
- **debt:** The README's uv install command uses `--force`, so it also works when MemPalace is already installed.
### Deprecated
### Removed
### Fixed
### Security
- **risk:** Only repository admins can create, move or delete `v*` tags.
- **risk:** GitHub releases are immutable once published.
- **risk:** The release workflow refuses a tag whose commit is not on main.

---
## [0.2.0] - 2026-12-27

### Added
### Changed
### Deprecated
### Removed
### Fixed
- **defect:** The release workflow writes the SBOM and GoReleaser's output under `build/`, so GoReleaser sees a clean checkout and keeps the wheel and sdist in `dist/`.
### Security

---
## [0.1.0] - 2026-12-27

### Added
- **feature:** LanceDB storage backend for MemPalace, registered as `lance` through the `mempalace.backends` entry point.
- **feature:** Exact cosine vector search, BM25 lexical search, metadata facets, and newest-first reads by `filed_at`.
- **feature:** `compact` maintenance, which merges small fragments and prunes old table versions.
- **debt:** `make reset CONFIRM=yes` moves the MemPalace config aside and creates an empty lance palace.
- **debt:** Makefile and `sbin/` scripts for dependencies, the virtual environment, tests, fuzzing, benchmarks, coverage, lint, and vulnerability checks.
- **debt:** `uv.lock` pins every dependency with hashes; `make install` installs from it exactly and `make lock` upgrades it.
- **debt:** Dependabot updates for `uv.lock` and GitHub Actions.
### Changed
### Deprecated
### Removed
### Fixed
- **defect:** Compaction no longer fills the disk during long mines: it runs every 64 table versions across processes, leaves full fragments alone, and prunes versions older than 5 minutes.
### Security
- **risk:** Releases are signed keylessly with Sigstore, carry build provenance and SBOM attestations, and publish to PyPI through trusted publishing.
- **risk:** Every GitHub Action is pinned by commit SHA.
- **risk:** `make vuln` accepts chromadb advisories PYSEC-2026-311 and PYSEC-2026-3813 through PYSEC-2026-3815, and orjson advisories PYSEC-2026-4403 through PYSEC-2026-4406. None has a fixed release, both packages are required only through mempalace, and every advisory is in chromadb's server or its HTTP client, which a palace never runs.

[Unreleased]: https://github.com/sixafter/mempalace-lancedb/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/sixafter/mempalace-lancedb/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/sixafter/mempalace-lancedb/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/sixafter/mempalace-lancedb/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/sixafter/mempalace-lancedb/compare/443733889febc3da99ed16221a7cd2e57875546d...v0.1.0

[MUST]: https://datatracker.ietf.org/doc/html/rfc2119
[MUST NOT]: https://datatracker.ietf.org/doc/html/rfc2119
[SHOULD]: https://datatracker.ietf.org/doc/html/rfc2119
[SHOULD NOT]: https://datatracker.ietf.org/doc/html/rfc2119
[MAY]: https://datatracker.ietf.org/doc/html/rfc2119
[SHALL]: https://datatracker.ietf.org/doc/html/rfc2119
[SHALL NOT]: https://datatracker.ietf.org/doc/html/rfc2119
[REQUIRED]: https://datatracker.ietf.org/doc/html/rfc2119
[RECOMMENDED]: https://datatracker.ietf.org/doc/html/rfc2119
[NOT RECOMMENDED]: https://datatracker.ietf.org/doc/html/rfc2119
