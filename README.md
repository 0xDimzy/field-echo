# field-echo

`field-echo` catches a quiet API bug: a request says who must approve a plan,
what its maximum amount is, or when it may start; the response says `ready`,
but one of those fields has been dropped or changed.

It is a small, dependency-free Python CLI and library for contract tests. It
compares JSON documents you already have. **It makes no network requests** and
is meant for fixtures, CI, and APIs you own or are authorised to test.

This is a new alpha project. It does not claim adoption it has not earned.

## Why explicit rules?

Good APIs do not echo every request field, and response names often differ.
`field-echo` therefore checks the fields your contract says must survive, and
where they must appear. That keeps server-generated IDs and intentional
omissions from becoming noise.

## Install

From a checkout:

```bash
python -m pip install .
```

Python 3.10 or newer is required. There are no runtime dependencies.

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

Exit code `0` means the contract passed, `1` means findings met the failure
threshold, and `2` means an input or rules error.

## Rules

```json
{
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

Paths use dots and list indexes, for example `items[0].id`; `$` is the root.
Keys containing dots or brackets are not supported.

| Check | Meaning |
| --- | --- |
| `equals` | Same JSON value; `true` is not `1`, and `"1"` is not `1` |
| `number_equals` | Same finite decimal, so `"250.00"` equals `250` |
| `present` | The response path exists |
| `absent` | The response path must not exist |
| `contains` | A list contains the value, an object has the key, or a string contains the text |

A field may also use:

- `"expected": ...` instead of a request path;
- `"required": false` to skip a rule when the request omits that field;
- `"severity": "warning"` and CLI `--fail-on warning`;
- `"normalize": ["strip", "casefold"]` when case and surrounding whitespace
  are genuinely insignificant.

Values for names or paths that look like passwords, tokens, cookies, or API
keys are redacted in CLI output. `--redact-all` redacts every value. Rules
should still avoid putting real secrets in fixtures.

## Start rules from a request

```bash
field-echo init request.json --ignore trace --output rules.json
```

This creates same-path rules for request leaves. Review them: remove fields
the API should not echo and correct response paths before using them in CI.
Running `check` without `--rules` uses those same-path rules directly.

## Library

```python
from field_echo import check_contract

findings = check_contract(request, response, rules)
assert not [item for item in findings if item.severity == "error"]
```

## Limits

- JSON documents only; capturing HTTP traffic is deliberately out of scope.
- It checks declared fields, not whether a whole schema is valid. Use it next
  to JSON Schema or OpenAPI validation, not instead of them.
- It cannot tell whether an omission is a security bug. The rule records your
  contract; the finding says the response broke it.

## Development

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

Contributions and real-world contract examples are welcome. Please use
synthetic fixtures and never include credentials or another service's private
data in an issue.

MIT licensed.
