# Security

`field-echo` reads local JSON files and makes no network requests. It has no
runtime dependencies, stores no state, and sends nothing anywhere. The
security questions that remain are about your fixtures and your logs.

## Fixtures

Treat fixtures as sensitive anyway: do not commit real credentials, tokens,
or private API responses. The examples in this repository are synthetic, and
yours should be too. A contract test rarely needs a real value — it needs a
value that must survive.

## Redaction is a safety net, not a guarantee

Values are redacted in every output format (text, JSON, JUnit, SARIF) when:

- the field name or a path looks sensitive (passwords, secrets, tokens,
  authorization, API or private keys, cookies, and similar), or
- the field sets `"redact": true`, or
- the CLI is run with `--redact-all`.

Redaction covers values only. Field names, paths, batch case names, and
object keys (including a sensitive key whose value was hidden) are reported
as written, in every format and in `ContractError` messages — so a secret
spelled in a key or a name still reaches the log.

Name-based detection is a heuristic. It will miss a secret in a field called
`note`, and it cannot know that an approver ID is sensitive in your system.
If a value must never reach a log, mark the field `redact`, use
`--redact-all` in CI, or keep the value out of the fixture entirely.

## Input limits

- Inputs are limited to 10 MiB by default (`--max-bytes`, on every command)
  and 100 levels of nesting, the library refuses Python values past 200
  levels, and `unordered_equals` refuses to pair more than 500 items. That
  bounds the obvious blow-ups; it is not a promise that every hostile
  10 MiB document is fast, since many wildcard rules over a large document
  are still real work.
- Duplicate JSON keys and `NaN`/`Infinity` are rejected. A document that two
  parsers would read differently should not pass a contract check quietly.
- Decimal numbers are read exactly as `Decimal`.
- Unknown keys in a rules document are rejected, so a misspelled `redact` or
  `severity` fails loudly.
- The `matches` check limits the pattern to 500 characters and requires a
  full match. Rules are still code you run: a pattern from an untrusted
  source can be slow, so treat rules files as trusted input, like tests.

## Scope

This tool compares documents you already have. It does not call APIs, probe
endpoints, or test anyone else's system, and it should only be pointed at
fixtures from APIs you own or are authorised to test.

## Reporting a vulnerability

To report a vulnerability in this project, use GitHub's private vulnerability
reporting for this repository if it is available. If it is not, open an issue
that describes the impact without including an exploit or a sensitive
fixture, and ask for a private channel.

Only the latest release is supported during alpha. There is no PyPI release
yet; if you installed from GitHub, the commit you pinned is the version you
are running.
