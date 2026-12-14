# Recipes

All fixtures below are synthetic. Keep yours that way: invent approvers,
limits, expiries, and currencies, and never commit a real credential or a
private API response.

A note on versions first. `field-echo` is alpha and not on PyPI, so every
recipe installs from GitHub. Pin a commit you have reviewed rather than
tracking a moving branch in CI.

## pytest

Installing the package registers a pytest plugin through the `pytest11` entry
point, which provides the `assert_field_echo` fixture. pytest is not a
dependency of `field-echo`; the plugin only loads when pytest is already
there.

```python
import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_plan_keeps_its_approver_and_limit(assert_field_echo):
    assert_field_echo(
        load("plan-request.json"),
        load("plan-response.json"),
        load("plan-rules.json"),
    )
```

The fixture asserts the contract and fails the test with the findings when a
ruled field was dropped or changed, so the test body states the contract and
nothing else.

If you would rather inspect findings yourself — to allow warnings, say — use
the library directly:

```python
from field_echo import check_contract


def test_plan_contract_has_no_errors():
    findings = check_contract(
        load("plan-request.json"),
        load("plan-response.json"),
        load("plan-rules.json"),
    )
    assert [item for item in findings if item.severity == "error"] == []
```

One caution about loading fixtures with plain `json.loads`, as above: Python's
default parser reads decimals as binary floats and keeps the last of any
duplicate keys. The CLI reads inputs strictly (exact `Decimal`, duplicates
and `NaN`/`Infinity` rejected). If exact amounts matter in a test, pass
`parse_float=Decimal` to `json.loads`, or check the fixture pair through the
CLI in CI as well.

## GitHub Actions, using this repository's action

The repository ships a composite action (`action.yml`). It sets up Python and
runs `field-echo` straight from the action's own checkout — no `pip install`,
so no PyPI round trip for build dependencies, and there are no runtime
dependencies to install. `actions/setup-python` may still download a Python;
the check itself makes no network requests. Inputs are passed through the
environment and a bash array, never interpolated into a script or evaluated.

```yaml
name: Contract

on:
  push:
  pull_request:

permissions:
  contents: read

jobs:
  field-echo:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: 0xDimzy/field-echo@main
        with:
          request: fixtures/plan-request.json
          response: fixtures/plan-response.json
          rules: fixtures/plan-rules.json
          fail-on: error
          format: text
```

| Input | Required | Default | Meaning |
| --- | --- | --- | --- |
| `request` | yes | — | Request JSON path, relative to your checkout |
| `response` | yes | — | Response JSON path |
| `rules` | no | same-path rules | Rules JSON path |
| `fail-on` | no | `error` | `error`, `warning`, or `never` |
| `format` | no | `text` | `text`, `json`, `junit`, or `sarif` |

`@main` above is a placeholder for the commit you reviewed; pin that commit
SHA in a real workflow. The step fails with the CLI's exit code, so `1` means
the contract broke and `2` means the fixtures or rules are broken.

For anything beyond one pair — batches, several contracts, report files —
install the CLI in the workflow and call it directly, as below.

## JUnit and SARIF reports in CI

```yaml
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install field-echo from GitHub
        run: python -m pip install "git+https://github.com/0xDimzy/field-echo.git@REPLACE_WITH_A_REVIEWED_COMMIT_SHA"
      - name: Check the plan contract
        run: |
          field-echo check fixtures/plan-request.json fixtures/plan-response.json \
            --rules fixtures/plan-rules.json \
            --format junit --redact-all --output field-echo-junit.xml
      - name: Keep the report
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: field-echo-report
          path: field-echo-junit.xml
```

Swap `--format junit` for `--format sarif` (and the file name) if your CI
ingests SARIF with logical locations, or `--format json` if another script
consumes the result. The SARIF report names response paths, not files and
lines, because a JSON document has no honest line to point at — GitHub code
scanning, which expects physical locations, is not a target.

Two details worth copying:

- `--redact-all` in CI. Report files become artifacts that outlive the run;
  field names and paths are usually enough to debug from, and values can be
  reproduced locally from the fixture.
- `if: always()` on the upload, so the report survives the failing check that
  produced it.

While adopting the tool, `--fail-on never` produces the same report without a
red build. Input and rules errors still exit `2`, so a broken fixture is
never mistaken for a passing contract.

## pre-commit

The hook runs `field-echo` with arguments you supply. It does not receive
filenames (`pass_filenames: false`) and always runs, because a contract is
about a named set of fixtures, not about whichever files happen to be staged.

```yaml
repos:
  - repo: https://github.com/0xDimzy/field-echo
    rev: REPLACE_WITH_A_REVIEWED_COMMIT_SHA
    hooks:
      - id: field-echo
        args:
          - check
          - fixtures/plan-request.json
          - fixtures/plan-response.json
          - --rules
          - fixtures/plan-rules.json
```

A lighter variant validates only the rules file on every commit, and leaves
the fixture checks to CI:

```yaml
      - id: field-echo
        name: field-echo rules
        args: [validate, fixtures/plan-rules.json]
```

## Batch fixtures

When one directory holds many contracts, a manifest keeps CI to one command.
Relative paths are relative to the manifest, so the directory can move.
`batch` accepts the same `--format`, `--fail-on`, `--redact-all`,
`--max-bytes`, and `--output` flags as `check`.

```text
fixtures/
  manifest.json
  plan-rules.json
  plan-request.json
  plan-response.json
  expiry-request.json
  expiry-response.json
```

```json
{
  "cases": [
    {
      "name": "plan keeps approver and limit",
      "request": "plan-request.json",
      "response": "plan-response.json",
      "rules": "plan-rules.json"
    },
    {
      "name": "expiry is echoed",
      "request": "expiry-request.json",
      "response": "expiry-response.json"
    }
  ]
}
```

```bash
field-echo batch fixtures/manifest.json
```

`rules` is optional per case; a case without it uses same-path starter rules,
which is only sensible when the response really does mirror the request.
Give cases names that read as the promise being checked — when a batch fails,
the name is the first thing anyone sees.

A runnable version, with one passing and one deliberately failing case, is in
[`examples/batch/`](../examples/batch/).

## Starting from a request you already have

```bash
field-echo init fixtures/plan-request.json --ignore trace \
  --output fixtures/plan-rules.json
field-echo validate fixtures/plan-rules.json
```

Then edit the generated rules before trusting them: delete fields the API
should not echo, fix response paths where the shapes differ, switch amounts
to `number_equals`, and mark anything sensitive `redact`. Generated rules are
a draft of a contract, not the contract.
