# field-echo

`field-echo` catches a quiet API bug: a request says who must approve a plan,
what its maximum amount is, or when it may start; the response says `ready`,
but one of those fields has been dropped or changed.

It is a small, dependency-free Python CLI and library for contract tests. It
compares JSON documents you already have, locally. **It makes no network
requests** and is meant for fixtures, CI, and APIs you own or are authorised
to test.

> **Status: alpha, and new.** This repository was created on 14 December
> 2026. It is not on PyPI, and there are no proven users or downloads to
> point at yet. The rules format may still change before 1.0. What is here
> is a small tool with tests and honest limits, not a production-proven one.

## Why explicit rules?

Good APIs do not echo every request field, and response names often differ.
`field-echo` therefore checks the fields your contract says must survive, and
where they must appear. That keeps server-generated IDs and intentional
omissions from becoming noise.

It is not a replacement for JSON Schema or OpenAPI validation. Those answer
"is this document the right shape?"; `field-echo` answers the narrower
question "did the critical values from this request survive into this
response, unchanged?"

## Install

There is no PyPI release yet. Install from a checkout:

```bash
git clone https://github.com/0xDimzy/field-echo.git
cd field-echo
python -m pip install .
```

or directly from GitHub:

```bash
python -m pip install "git+https://github.com/0xDimzy/field-echo.git"
```

Python 3.10 or newer is required. There are no runtime dependencies. Pin a
commit you have reviewed if you use this in CI; `main` can move.

## Example

The included request asks for an approver and a maximum of `250.00`. The
response is marked ready, omits the approver, and raises the limit to `2500`.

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

Exit code `0` means no finding met the failure threshold, `1` means findings
did, and `2` means an input or rules error.

## Rules, in short

```json
{
  "version": 1,
  "fields": [
    {
      "name": "approver",
      "request": "approver",
      "response": "plan.approver",
      "check": "equals"
    },
    {
      "name": "maximum amount",
      "request": "maxAmount",
      "response": "plan.limit",
      "check": "number_equals"
    }
  ]
}
```

Every field takes a `response` path. Most checks also take exactly one of
`request` (a path into the request) or `expected` (a literal value);
`type_is` and `matches` take only `expected`, and `present`/`absent` take no
`expected` and may omit `request` too. Unknown keys are rejected, so a typo
in a rule fails loudly instead of being ignored.

Paths come in two spellings: dotted (`plan.items[0].limit`, `$` for the root)
and JSON Pointer, RFC 6901 (`/plan/items/0/limit`, with `~0` and `~1`
escapes) for keys that contain dots or slashes.

Dotted paths also support wildcards: `*` and `[*]` mean the same thing, and
either spelling walks an object (sorted keys) or a list (index order).
`items[*].limit` in the request is
paired with `plan.items[*].limit` in the response capture by capture, so item
1 is checked against item 1 — not against whichever item happens to match:

```json
{
  "name": "item limit",
  "request": "items[*].limit",
  "response": "plan.items[*].limit",
  "check": "number_equals"
}
```

See [`examples/wildcard/`](examples/wildcard/) for a runnable version.

| Check | Meaning |
| --- | --- |
| `equals` | Same JSON value, strictly; `true` is not `1`, `"1"` is not `1` |
| `number_equals` | Same exact decimal, so `"250.00"` equals `250`; optional `tolerance` |
| `present` / `absent` | The response path must, or must not, exist |
| `contains` | A list contains the value, an object has the key, or a string contains the text |
| `unordered_equals` | Same list items, in any order |
| `one_of` | The response value is one of the expected values |
| `type_is` | The response value is a named JSON type |
| `matches` | The response string fully matches a regular expression |

Fields can also set `required`, `severity` (`error` or `warning`),
`normalize` (`strip`, `casefold`), `coerce` (`numeric_strings`,
`bool_strings`), and `redact`. The full reference is
[docs/rules.md](docs/rules.md), and
[schemas/rules.schema.json](schemas/rules.schema.json) gives editors
something to complete against.

Decimal numbers are read exactly, as `Decimal`, never through binary floats:
a limit of `0.1` is checked as `0.1`. Duplicate JSON keys and
`NaN`/`Infinity` are rejected rather than silently accepted.

Values whose field names or paths look sensitive (passwords, tokens, cookies,
API keys, and similar) are redacted in every output format, as is any field
with `"redact": true`. `--redact-all` redacts every value. Only values are
redacted — field names, paths, case names and object keys are reported as
written. Redaction is a safety net for logs, not a reason to put real
secrets in fixtures.

## CLI, in short

```bash
# One request/response pair; --rules omitted means same-path starter rules
field-echo check request.json response.json --rules rules.json
field-echo check request.json response.json --rules rules.json \
  --format junit --fail-on warning --output report.xml

# Many fixture pairs from one manifest (see examples/batch/)
field-echo batch examples/batch/manifest.json

# Starter rules from a request — review them before trusting them
field-echo init request.json --ignore trace --output rules.json

# Check a rules file on its own
field-echo validate rules.json
```

Output formats are `text`, `json`, `junit`, and `sarif`. One input may be
`-` for stdin. Every command limits inputs to 10 MiB by default
(`--max-bytes`) and 100 levels of nesting. `batch` takes the same report
flags as `check`. Details: [docs/cli.md](docs/cli.md).

## Library and pytest

```python
from field_echo import assert_contract, check_contract

findings = check_contract(request, response, rules)   # list of Finding
assert_contract(request, response, rules)             # raises ContractError
```

Installing the package also registers a pytest fixture, `assert_field_echo`,
so a test can state the contract in one line. See
[docs/recipes.md](docs/recipes.md) for pytest, GitHub Actions, pre-commit,
JUnit/SARIF in CI, and batch fixtures.

## Limits

- JSON documents only; capturing HTTP traffic is deliberately out of scope.
- It checks declared fields, not whether a whole schema is valid. Use it next
  to JSON Schema or OpenAPI validation, not instead of them.
- There is no OpenAPI or JSON Schema importer and no snapshot/baseline mode
  in v0.2. [docs/roadmap.md](docs/roadmap.md) explains why, without promising
  dates.
- It cannot tell whether an omission is a security bug. The rule records your
  contract; the finding says the response broke it.
- Alpha: the rules format and report shapes may change before 1.0, and the
  tool has no track record yet beyond its own tests.

## Documentation

- [docs/rules.md](docs/rules.md) — complete rules reference
- [docs/cli.md](docs/cli.md) — commands, flags, exit codes, input limits
- [docs/recipes.md](docs/recipes.md) — pytest, GitHub Actions, pre-commit, CI reports, batches
- [docs/architecture.md](docs/architecture.md) — modules and design decisions
- [docs/roadmap.md](docs/roadmap.md) — what is deliberately not here yet

## Development

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

Contributions and synthetic contract examples are welcome; see
[CONTRIBUTING.md](CONTRIBUTING.md). Never include credentials or another
service's private data in an issue.

MIT licensed.
