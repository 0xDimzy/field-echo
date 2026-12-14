# Changelog

All notable changes to this project are recorded here. Dates are the dates
the work was actually done; this is a new project and its history is short.

## 0.2.0 — 2026-12-14

Alpha. Not published to PyPI; install from a checkout or from GitHub.

### Added

- JSON Pointer paths (RFC 6901, `/a/b` with `~0` and `~1` escapes) alongside
  dotted paths, so keys containing dots or slashes can be ruled.
- Wildcards in dotted paths: `*` and `[*]`. Objects are walked in key order,
  lists in index order. A wildcard request path is paired with the response
  path by equal captures, and a literal `expected` value or concrete request
  path checked against a wildcard response path is applied to every match.
- New checks: `unordered_equals`, `one_of`, `type_is`, and `matches`
  (regular-expression full match, pattern limited to 500 characters).
- Field options: `tolerance` for `number_equals`, `redact`, and `coerce`
  (`numeric_strings`, `bool_strings`). Rules documents may carry `version`
  (1), `name`, `description`, and `$schema`.
- CLI: `batch` for a manifest of fixture cases, with the same report flags
  as `check`, `validate` for a rules file on its own, `--version`, JUnit and
  SARIF output formats, `--fail-on never`, `--max-bytes` on every command,
  and `--output` on `check` and `batch`.
- Library: `assert_contract` (raising `ContractError`), `validate_rules`,
  `resolve_path`, and the `Match` type, alongside the existing
  `check_contract`, `make_rules`, `get_path`, `Finding`, and `RuleError`.
- A pytest fixture, `assert_field_echo`, registered through the `pytest11`
  entry point. pytest itself is not a dependency.
- Documentation under `docs/`, a JSON Schema for rules files at
  `schemas/rules.schema.json`, wildcard and batch examples, a composite
  GitHub Action (`action.yml`), and a pre-commit hook definition.

### Changed

- Input handling is stricter: decimal numbers are read exactly as `Decimal`,
  duplicate JSON keys and `NaN`/`Infinity` are rejected, inputs default to a
  10 MiB size limit and 100 levels of nesting, and unknown keys in a rules
  document are rejected instead of ignored.
- Redaction (sensitive-looking names, `"redact": true`, `--redact-all`)
  applies to every output format, not only text and JSON.

### Not in this release

- No OpenAPI or JSON Schema importer, and no snapshot/baseline mode. See
  `docs/roadmap.md` for the reasoning; neither has a promised date.

## 0.1.0 — 2026-12-14

- First alpha release, the same day the repository was created.
- Explicit JSON request/response rules with dropped, changed, missing, and
  unexpected-field findings.
- Text and JSON CLI output, CI-friendly exit codes, starter-rule generation,
  sensitive-value redaction, and a Python library API.
