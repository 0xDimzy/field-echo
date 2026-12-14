# Contributing

Issues and pull requests are welcome. This is a new alpha project, so a clear
bug report with a small synthetic fixture is worth as much as a patch.

## Ground rules

- **Synthetic fixtures only.** Never include credentials, personal data, or
  private responses from a real service — in issues, tests, or examples.
  Invent approvers, limits, expiries, and currencies.
- **No runtime dependencies.** The package must keep installing and running
  on a bare Python 3.10+ standard library. A change that needs a dependency
  needs to argue for it first, in an issue.
- **Local only.** `field-echo` makes no network requests, and contributions
  should not add any. Capturing HTTP traffic is out of scope.
- **Exact numbers.** Decimal values go through `Decimal`, never binary
  floats, anywhere a comparison or a report depends on them.
- **Honest claims.** Documentation describes what the code does today. No
  adoption, coverage, or compatibility claims that cannot be checked in this
  repository, and no promised dates in the roadmap.

## Running the tests

No test dependencies are required; the suite is `unittest`:

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

Or, from an installed checkout:

```bash
python -m pip install .
python -m unittest discover -s tests -v
```

The broken example is also a smoke test — it must exit `1` with two findings:

```bash
field-echo check examples/request.json examples/response.json \
  --rules examples/rules.json
echo $?
```

## Making a change

- Add a test for behaviour changes, including the failure case: a check that
  passes when it should fail is the bug this tool exists to catch.
- Update `docs/rules.md` or `docs/cli.md` when the rules format or CLI
  changes, and `schemas/rules.schema.json` when the rules format does. The
  runtime validator is authoritative; the schema should not drift from it.
- Keep unknown keys rejected. New rule options are added to the validator,
  the schema, and the docs in the same change.
- Add a `CHANGELOG.md` entry under an unreleased heading, dated when the
  release is actually cut.

## Reporting a bug

Include the synthetic request, response, and rules; the exact command; the
output you got; and the output you expected. If a fixture came from a real
API, rewrite it until nothing real remains.
