# Rules reference

A rules document is JSON. It names the fields that must survive from a
request into a response, where each one must appear, and how strictly it is
compared. Rules are explicit on purpose: an API is not obliged to echo every
request field, so `field-echo` only checks what you declare.

```json
{
  "$schema": "../schemas/rules.schema.json",
  "version": 1,
  "name": "plan contract",
  "description": "Approver, limit, currency, and start time must survive.",
  "fields": [
    {
      "name": "approver",
      "request": "approver",
      "response": "plan.approver",
      "check": "equals"
    }
  ]
}
```

[`schemas/rules.schema.json`](../schemas/rules.schema.json) is a JSON Schema
(draft 2020-12) for editors and other tooling. **The runtime validator in
`field-echo` itself is authoritative.** A schema cannot express every
cross-field rule — for example that a wildcard request path and its response
path must carry the same number of wildcards, or that a path must parse — so
a document can satisfy the schema and still be rejected by
`field-echo validate`. When the two disagree, the runtime wins and the schema
has a bug.

## Document keys

| Key | Required | Meaning |
| --- | --- | --- |
| `fields` | yes | Non-empty array of field rules |
| `version` | no | Rules format version; if present it must be `1` |
| `name` | no | Short name for the contract |
| `description` | no | Longer explanation, for the next reader |
| `$schema` | no | Pointer to the JSON Schema, for editors |

Unknown keys are rejected, at document level and inside a field. A misspelled
`severity` or `redact` is an error (exit code `2`), never a silently ignored
option.

## Field keys

| Key | Required | Meaning |
| --- | --- | --- |
| `response` | yes | Path of the value in the response |
| `request` | see below | Path of the value in the request |
| `expected` | see below | Literal expected value, instead of a request path |
| `name` | no | Human name used in reports; defaults to a path |
| `check` | no | Comparison to run; default `equals` |
| `required` | no | Default `true`. See below |
| `severity` | no | `error` (default) or `warning` |
| `normalize` | no | Array drawn from `strip`, `casefold` |
| `coerce` | no | Array drawn from `numeric_strings`, `bool_strings` |
| `tolerance` | no | Allowed difference; only with `number_equals` |
| `redact` | no | `true` keeps this field's values out of every report |

Which of `request` and `expected` a field takes depends on the check:

- `equals`, `number_equals`, `contains`, `unordered_equals`, `one_of` —
  exactly one of the two.
- `type_is`, `matches` — `expected` only; a `request` path is rejected.
- `present`, `absent` — no `expected` (it is rejected), and `request` is
  optional, so a field may carry neither.

`request` says "the response must carry whatever the request asked for";
`expected` says "the response must carry this literal", which is how you pin
a currency, a status, or an expiry shape that does not come from the request
at all. The two are never accepted together.

`required: false` matters when the request omits the field: the rule is
skipped instead of reporting the request itself as incomplete. Use it for
genuinely optional request fields. With the default `true`, a request that
does not contain a ruled field is a finding, because a fixture that lost the
field would otherwise pass every check vacuously. It only has an effect when
there is a `request` path to be missing, and `absent` ignores the request
side entirely.

`severity: "warning"` still reports the finding; whether it fails the run is
decided by `--fail-on` (see [cli.md](cli.md)).

## Paths

### Dotted paths

```text
$                  the whole document
approver           a top-level key
plan.limit         nested keys
plan.items[0].id   a list index
items[*].limit     a wildcard segment
limits.*           the same wildcard, spelled the other way
```

### JSON Pointer paths

A path starting with `/` is a JSON Pointer (RFC 6901):

```text
/plan/limit
/plan/items/0/id
/a~1b              the key "a/b"   (~1 is a literal /)
/a~0b              the key "a~b"   (~0 is a literal ~)
```

Use a pointer when a key contains a dot or brackets, is empty, or is `*` —
the keys dotted paths cannot spell. Inside a pointer, `*` is a literal key
named `*`, not a wildcard, `/` alone is the empty key, and a segment meeting
a list must be a plain index: `-` and leading zeros (`/01`) are rule errors,
while any other non-index simply does not exist. There is no empty path; `$`
is the whole document.

### Wildcards

Wildcards exist only in dotted paths, and the two spellings are identical:
`*` and `[*]` each walk an object in sorted key order or a list in index
order, whichever they meet. `a.*` on a list and `a[*]` on an object both
work. Order is deterministic so reports are stable between runs. Captures
keep their type, so an object key `"0"` never pairs with list index `0`.

There are two pairing modes:

1. **Wildcard request, wildcard response.** The two paths must contain the
   same number of wildcards, and matches are paired by equal captures.
   `items[*].limit` against `plan.items[*].limit` checks request item 0
   against response item 0, item 1 against item 1, and so on. An item whose
   limit was changed is reported at its own concrete path, and an item that
   is missing from the response is a dropped-field finding — a different item
   that happens to carry the right value does not cover for it.

   ```json
   {
     "name": "item limit",
     "request": "items[*].limit",
     "response": "plan.items[*].limit",
     "check": "number_equals"
   }
   ```

2. **Concrete source, wildcard response.** A literal `expected` value, or a
   concrete request path, checked against a wildcard response path is
   applied to every match. This is how you say "every item is in the currency
   the request asked for":

   ```json
   {
     "name": "item currency",
     "request": "currency",
     "response": "plan.items[*].currency",
     "check": "equals"
   }
   ```

A wildcard response path that matches nothing does not pass quietly; there
was nothing to check, and that is reported as dropped rather than treated as
success. `absent` is the one exception, by definition: no match is exactly
what it asks for. Response matches with no request partner are not findings;
this tool checks that ruled values survived, not that nothing was added.

See [`examples/wildcard/`](../examples/wildcard/) for both modes in one
runnable fixture.

## Checks

| Check | Passes when |
| --- | --- |
| `equals` | The values are the same JSON value, strictly |
| `number_equals` | The values are the same exact decimal, within `tolerance` if given |
| `present` | The response path exists |
| `absent` | The response path does not exist |
| `contains` | A list contains the value, an object has the key, or a string contains the text |
| `unordered_equals` | Both lists hold the same items, in any order |
| `one_of` | The response value is one of the expected values |
| `type_is` | The response value is the named JSON type |
| `matches` | The response string fully matches the regular expression |

### `equals`

Strict JSON equality. `true` is not `1`, `"1"` is not `1`, and `null` is not
a missing field. Numbers are compared as exact `Decimal` values, so no
binary-float rounding creeps in. Objects must have the same keys and values;
lists must match item for item, in order (use `unordered_equals` if order
genuinely does not matter).

### `number_equals`

Both sides are read as exact decimals; a numeric string counts, so a request
limit of `"250.00"` equals a response limit of `250`. This is the check for
money and limits, where the request and response often disagree about whether
an amount is a string. Booleans and non-numeric values never pass.

`tolerance` allows a stated difference, and is only accepted with this check:

```json
{
  "name": "converted limit",
  "request": "maxAmount",
  "response": "plan.limit",
  "check": "number_equals",
  "tolerance": 0.01
}
```

Keep tolerances small and deliberate. A tolerance wide enough to hide a
changed limit defeats the tool.

### `present` and `absent`

`present` checks existence only — the value itself, including `null`, is not
compared. `absent` is the opposite: the response must not carry the path at
all, which is how you rule that an internal note or a debug field stays out of
a response.

Neither takes `expected`, `normalize`, `coerce`, or `tolerance`. `request` is
optional for both: `present` with a request path pairs wildcards as usual and
reports a missing request field, while `present` alone needs at least one
response match. `absent` reports every response match as `unexpected` and
ignores the request side entirely, `required` included.

### `contains`

Depends on the response value: a list must contain the expected value
(strictly, as in `equals`), an object must have the expected string as a key,
and a string must contain the expected text. Anything else fails.

### `unordered_equals`

Both sides must be lists holding the same items under strict equality, in any
order. Duplicates count: `["a", "a"]` is not `["a"]`.

Pairing is a real matching over pairwise comparisons, not a greedy pass, so
its cost grows faster than the list. Lists of equal length over 500 items are
refused with an error (CLI exit `2`) instead of hanging; lists of different
lengths are simply a finding. Rule a smaller field, or compare in order.

### `one_of`

The allowed values are an array — `expected`, or the list at the `request`
path — and the response value must strictly equal one of them. An empty array
allows nothing, so it is always a finding.

```json
{
  "name": "status",
  "expected": ["ready", "pending"],
  "response": "status",
  "check": "one_of"
}
```

### `type_is`

`expected` names a JSON type: `null`, `boolean`, `number`, `integer`,
`string`, `array`, or `object`. `integer` is narrower than `number`, and a
boolean is never a number. A JSON `2.0`, read as an exact `Decimal`, is an
integer here; a Python `float` handed to the library never is. `normalize`
and `coerce` are rejected with this check rather than ignored. Useful for server-generated values whose content
you cannot pin but whose type must not drift:

```json
{
  "name": "expiry",
  "expected": "string",
  "response": "plan.expires_at",
  "check": "type_is"
}
```

### `matches`

`expected` is a regular expression that must match the **whole** response
string (a full match, not a substring search), and may be at most 500
characters.

```json
{
  "name": "expiry shape",
  "expected": "\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}Z",
  "response": "plan.expires_at",
  "check": "matches"
}
```

Rules files are trusted input, like tests: the length limit keeps patterns
reviewable, but a pattern you did not write can still be slow. See
[../SECURITY.md](../SECURITY.md).

## Normalising and coercing

Both are opt-in, per field, because each one throws away a distinction the
contract might care about.

- `"normalize": ["strip"]` ignores surrounding whitespace in strings;
  `"casefold"` ignores case. Both rewrite string values recursively, never
  object keys (rewriting keys could merge two entries), and for `matches`
  only the response value is rewritten, not the pattern. Use them when case
  and padding are genuinely insignificant — a currency code, perhaps; an
  approver ID, probably not.
- `"coerce": ["numeric_strings"]` lets an exactly numeric string compare as a
  number (`" 1 "` still needs `strip`); `"bool_strings"` does the same for
  the exact lowercase `"true"` and `"false"`. `coerce` is accepted only with
  `equals`, `unordered_equals`, `one_of`, and `contains` — where it reaches
  list members, not object keys or substrings — and rejected elsewhere,
  `number_equals` included, since that check already reads numeric strings.

If you find yourself coercing every field, the API's types are drifting and
the rules are hiding it. Prefer fixing the fixture or the API.

## Redaction

A field's expected and actual values are replaced in every output format when
the field name or a path looks sensitive (passwords, secrets, tokens,
authorization, API or private keys, cookies, and similar), when the field
sets `"redact": true`, or when the CLI runs with `--redact-all`. Sensitive
keys nested inside an otherwise ordinary object value are redacted too. The
finding itself — field, path, severity, message — is still reported, and so
are case names and object keys: redaction covers values only, so never spell
a secret in a name, a path, or a key.

Redaction is a heuristic safety net, not a guarantee. See
[../SECURITY.md](../SECURITY.md).

## Input strictness

Rules, requests, and responses are all read the same strict way: decimal
numbers exactly as `Decimal`, duplicate keys rejected, `NaN` and `Infinity`
rejected, a 10 MiB default size limit, and at most 100 levels of nesting.
Details and flags are in [cli.md](cli.md).

## Starter rules

`field-echo init request.json` writes same-path `equals` rules for the
request's leaves, and running `check` without `--rules` uses those rules
directly. Treat both as a starting point: delete fields the API should not
echo, correct response paths, and switch money to `number_equals` before the
rules go anywhere near CI.
