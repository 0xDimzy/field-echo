# Architecture

`field-echo` is deliberately small: a strict JSON reader, a pure checking
core, report renderers, and a thin CLI. This page records the decisions, so a
contributor can tell a load-bearing choice from an accident.

## Modules

| Module | Responsibility |
| --- | --- |
| `field_echo.core` | Paths, wildcards, rules validation, checks, findings. Pure: documents in, findings out |
| `field_echo.jsonio` | Reading JSON strictly — size and depth limits, exact decimals, duplicate keys and non-JSON constants rejected |
| `field_echo.reports` | Rendering findings as text, JSON, JUnit, and SARIF, with redaction applied in one place |
| `field_echo.cli` | Argument parsing, file and stdin handling, exit codes |
| `field_echo.pytest_plugin` | The `assert_field_echo` fixture, registered through the `pytest11` entry point |

The dependency direction is one way: `cli` uses `jsonio`, `core`, and
`reports`; `reports` knows what a finding is; `core` knows nothing about
files, terminals, or report formats. That is what makes the library usable
without the CLI, and the core testable with plain dictionaries.

Redaction lives with the reports, not in each renderer, so a new format
cannot forget it. A finding carries its values; whether they may be shown is
decided once, at rendering time, from the field name and paths, the field's
`redact` option, and `--redact-all`.

## Decisions

### No runtime dependencies

Python 3.10+ standard library only. A contract checker gets installed into
other people's CI and test environments, where every dependency is a version
conflict waiting to happen and a supply chain to audit. The work here — JSON,
decimals, regular expressions, XML escaping — is all in the standard library.
pytest support is an entry point, not an import at package level, so the
package installs and runs where pytest does not exist.

### Exact decimals, never binary floats

Decimal numbers are read as `Decimal` and compared as `Decimal`. The fields
this tool exists for are limits and amounts; `0.1` becoming
`0.1000000000000000055511151231257827` somewhere between the fixture and the
comparison would make findings unexplainable and tolerances meaningless.
Strict equality also keeps JSON types apart: `true` is not `1`, even though
Python disagrees, and `"1"` is not `1` unless a field explicitly coerces it.

### No network

No command fetches anything. `field-echo` compares documents the caller
already has — fixtures, recorded responses, test data. Capturing HTTP traffic,
calling APIs, and authenticating to anything are other tools' jobs, and
leaving them out keeps this one safe to run in CI with no credentials and no
egress. It also keeps the scope honest: this is a regression check for APIs
you own or are authorised to test, not a probing tool.

### Explicit rules, not inference

The tool does not guess which fields matter. Good APIs drop request fields on
purpose and rename others, so "everything must echo" produces noise, and
noise gets the check deleted. A rule is a written promise — this approver,
this limit, at this path, this strictly — and a finding says the response
broke that promise. `init` generates a draft from a request because starting
from a blank file is tedious, but the draft is meant to be edited, and the
docs say so every time it comes up.

The same reasoning rejects silent leniency elsewhere:

- Unknown keys in rules are errors, because a misspelled `redact` that is
  ignored is worse than a crash.
- Duplicate JSON keys and `NaN`/`Infinity` are errors, because a document
  two parsers read differently should not pass a contract check.
- A wildcard that matches nothing is a finding, not a vacuous pass
  (`absent` excepted, where no match is the point).
- An option where it would do nothing — `tolerance` outside `number_equals`,
  `coerce` outside the equality checks, `normalize` on `type_is` — is an
  error, not a shrug.
- `normalize` and `coerce` are opt-in per field, because each throws away a
  distinction the contract might care about.

### Wildcards pair by capture, not by search

`items[*].limit` against `plan.items[*].limit` pairs item 0 with item 0. The
alternative — "some response item has this limit" — would pass a response
that swapped two items' limits, which is exactly the kind of quiet change
this tool is for. Objects walk in sorted key order and lists in index order,
so reports are deterministic.

### Exit codes separate the contract from the check

`1` means findings met the threshold; `2` means the input, rules, or command
line were wrong and nothing was proven. CI that cannot tell those apart
eventually treats both as flakiness.

### Limits on inputs

10 MiB and 100 levels of nesting by default on documents the CLI reads, 200
levels for Python values handed to the library, a 500-character cap on
`matches` patterns, and at most 500 items paired by `unordered_equals`,
whose matching cost grows faster than the list. Fixtures are usually trusted,
but a checker that can be hung by a malformed file will be, usually at the
least convenient moment. These limits bound the obvious blow-ups, not every
slow input: a large document with many wildcard rules is still real work, and
rules remain trusted input all the same; see [../SECURITY.md](../SECURITY.md).

## What is not here

No OpenAPI or JSON Schema importer, no snapshot or baseline mode, no HTTP
capture, no schema validation of whole documents. Some of those are roadmap
questions and some are permanently other tools; [roadmap.md](roadmap.md)
separates the two.
