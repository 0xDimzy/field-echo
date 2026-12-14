# CLI reference

```text
field-echo check REQUEST RESPONSE [--rules RULES] [--format FORMAT]
                                  [--fail-on LEVEL] [--redact-all]
                                  [--max-bytes N] [--output FILE]
field-echo batch MANIFEST [--format FORMAT] [--fail-on LEVEL]
                                  [--redact-all] [--max-bytes N]
                                  [--output FILE]
field-echo init REQUEST [--ignore PATH]... [--output FILE] [--max-bytes N]
field-echo validate RULES [--max-bytes N]
field-echo --version
```

Everything is local. No command makes a network request, and no command
writes anything except a report or rules file you named with `--output`.

One input per run may be `-`, meaning stdin — handy when a response comes out
of another tool in a pipeline. Two `-` inputs in one run are an error, since
there is only one stdin.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | No finding met the failure threshold |
| `1` | Findings met the failure threshold |
| `2` | Input, rules, or usage error: unreadable file, invalid JSON, invalid rules, bad flag |

The distinction between `1` and `2` matters in CI: `1` means the contract
broke, `2` means the check itself is broken and nothing was proven either way.

## `check`

```bash
field-echo check examples/request.json examples/response.json \
  --rules examples/rules.json
```

```text
FAIL: 2 finding(s)
- [error] dropped approver: the ruled field is missing from the response (response: plan.approver)
  expected: "user-42"
- [error] changed maximum amount: the response value does not satisfy 'number_equals' (response: plan.limit)
  expected: "250.00"
  actual: 2500
```

Without `--rules`, same-path starter rules are built from the request's
leaves, exactly as `init` would write them. That is a quick smoke test, not a
contract: it assumes the response mirrors the request.

| Flag | Default | Meaning |
| --- | --- | --- |
| `--rules FILE` | same-path rules | Rules document; see [rules.md](rules.md) |
| `--format text\|json\|junit\|sarif` | `text` | Report format |
| `--fail-on error\|warning\|never` | `error` | Lowest severity that makes the exit code `1` |
| `--redact-all` | off | Redact every expected/actual value |
| `--max-bytes N` | 10 MiB | Size limit per input |
| `--output FILE` | stdout | Write the report here instead |

`--fail-on warning` fails the run on warnings too. `--fail-on never` reports
findings but exits `0` — useful while you are adopting the tool and want the
report in CI before you want the red build. Input and rules errors still exit
`2`; `never` does not hide a broken check.

Formats:

- `text` — the human report above.
- `json` — a machine-readable report with the overall result and the findings.
- `junit` — JUnit XML, for CI systems that render test reports.
- `sarif` — SARIF 2.1.0 with logical locations (the response path), never an
  invented file or line. That suits viewers that accept logical locations;
  GitHub code scanning expects physical file locations, so do not expect
  this report to upload there as-is.

Redaction applies to all four. A sensitive-looking name, `"redact": true` on
the field, or `--redact-all` keeps values out of JUnit and SARIF files exactly
as it keeps them out of the terminal. Report files get uploaded as CI
artifacts; treat them like logs.

## `batch`

One manifest, many fixture pairs:

```bash
field-echo batch examples/batch/manifest.json
```

```json
{
  "cases": [
    {
      "name": "passing plan",
      "request": "passing-request.json",
      "response": "passing-response.json",
      "rules": "rules.json"
    },
    {
      "name": "dropped approver",
      "request": "failing-request.json",
      "response": "failing-response.json",
      "rules": "rules.json"
    }
  ]
}
```

Relative paths are relative to the manifest file, not to the directory you
run the command from, so a fixtures directory can be moved or checked from
anywhere; absolute paths are used as written, and a manifest read from stdin
resolves relative paths against the current directory. `rules` is optional
per case; without it, that case uses same-path starter rules. Case `name` is
optional too (the response file name is used). Unknown manifest or case keys,
an empty `cases` array, and more than one `-` across the manifest and its
cases are errors, and one broken case fails the whole run with exit `2`,
named, instead of being skipped.

`batch` takes the same report flags as `check` — `--format`, `--fail-on`,
`--redact-all`, `--max-bytes`, and `--output`, with the same defaults. The
size limit applies to the manifest and to every file it names. The example
batch deliberately contains one passing and one failing case, so it exits
`1`.

## `init`

```bash
field-echo init request.json --ignore trace --ignore meta.request_id \
  --output rules.json
```

Writes same-path `equals` rules for the request's leaves, skipping anything
at or under an `--ignore` path. `--ignore` may be repeated, and a wildcard in
an ignore path covers one segment. Without `--output`, the rules go to
stdout. Ignoring every field is an error (exit `2`), not an empty rules file
that `validate` would then reject.

Review the result before using it. Generated rules claim every request field
must echo back at the same path, which is false for most real APIs: delete
server-generated and intentionally omitted fields, correct response paths,
and switch amounts to `number_equals`.

## `validate`

```bash
field-echo validate rules.json
```

Checks a rules document on its own — known keys, the `request`/`expected`
rules for each check (`present`/`absent` may omit both), parseable paths,
known checks and options, wildcard counts, `tolerance` and `coerce` only
where they belong — without needing a request or a
response. Run it in a pre-commit hook or an editor task so a rules typo is
caught when it is written, not when CI runs the fixtures.

This runtime validation is authoritative. The JSON Schema in
[`schemas/rules.schema.json`](../schemas/rules.schema.json) helps editors,
but cannot express every cross-field rule; see [rules.md](rules.md).

## `--version`

```bash
field-echo --version
```

Prints the package version. There is no PyPI release yet, so in CI the commit
you pinned matters as much as the version string.

## Input limits and strictness

Requests, responses, rules, and manifests are read the same way:

- **Size:** 10 MiB per input by default; `--max-bytes`, which every command
  accepts, changes it. It must be positive.
- **Nesting:** at most 100 levels.
- **Numbers:** decimals are read exactly as `Decimal`, never through binary
  floats. `0.1` stays `0.1`, and a large limit does not lose its last digits.
  An integer longer than Python's 4300-digit `int()` limit is read as an exact
  `Decimal` rather than crashing.
- **Duplicate keys are rejected.** `{"limit": 250, "limit": 2500}` is an
  error, not a coin flip between parsers.
- **`NaN`, `Infinity`, and `-Infinity` are rejected.** They are not JSON, and
  a limit of `Infinity` should never pass a contract check.

Any of these failing is exit code `2`: the input is not a document this tool
is willing to reason about. So is an `unordered_equals` check asked to pair
more than 500 items (see [rules.md](rules.md)), an unwritable `--output`
file, and a file that is not valid UTF-8.

The 100-level limit is the CLI's, on documents it reads. The library accepts
Python values nested up to 200 levels before raising `ValueError`.

## Library equivalents

The CLI is a thin shell over the library:

```python
from field_echo import (
    ContractError, Finding, Match, RuleError,
    assert_contract, check_contract, get_path, make_rules,
    resolve_path, validate_rules,
)
```

- `check_contract(request, response, rules)` returns a list of `Finding`.
- `assert_contract(request, response, rules, fail_on="error")` returns the
  findings below the threshold and raises `ContractError` when any meet it.
  The error message names fields and paths, never values.
- `validate_rules(rules)` raises `RuleError` for a malformed rules document.
- `make_rules(request, ignore=...)` builds the starter rules `init` writes.
- `get_path(document, path)` reads one concrete path;
  `resolve_path(document, path)` resolves a path that may contain wildcards,
  returning `Match` values.

See [recipes.md](recipes.md) for pytest and CI usage.
