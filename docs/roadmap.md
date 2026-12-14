# Roadmap

Honest version first: this repository was created on 14 December 2026, it is
alpha, it is not on PyPI, and it has no proven users yet. A roadmap written
before anyone has used a tool is mostly guesses, so this page records what is
deliberately absent and why, and what would have to be true before each thing
is built. There are no dates, because none would be honest.

## Not in v0.2

### OpenAPI and JSON Schema importers

The obvious request: "read my OpenAPI document and write the rules." It is
absent because a half-finished importer is worse than none.

A schema says what a request may contain and what a response may contain. It
usually does not say the thing `field-echo` checks: that this request's
approver must be that response's approver, unchanged, or that a limit sent as
a string must come back as the same decimal. Deriving rules from matching
field names would produce confident, wrong contracts — fields that share a
name but not a meaning, server-generated values ruled as echoes, amounts
checked with `equals` where the types legitimately differ. Doing it properly
means references, composition (`allOf`, `oneOf`), discriminators, nullable
and optional semantics, and a review step for everything inferred.

Until there is a design where the importer's output is a clearly-marked draft
and the inference rules are written down and tested, `field-echo init` from a
real request fixture is the honest starting point: it drafts from a document
you have, and you edit it.

### Snapshot and baseline mode

Also absent: recording today's response and failing when tomorrow's differs.

Snapshots answer a different question — "did anything change?" rather than
"did the fields that matter survive?" — and they bring their own problems:
server-generated IDs and timestamps need masking, ordering needs rules, and a
baseline recorded from an already-broken response enshrines the bug as the
expected output. Teams also learn to update snapshots without reading them,
which turns a contract check into a rubber stamp.

Explicit rules are the point of this tool. If a baseline mode ever exists, it
would need to keep that property — a reviewed list of fields, not a blob —
and there is no design for that yet.

### A PyPI release

Not yet. The package builds as a wheel and sdist and installs from a checkout
or from GitHub. Publishing is easy; publishing an alpha whose rules format
may still change, under a name people then pin, deserves a little more
confidence than a brand-new project has earned. Pin a commit in the meantime.

## Permanently out of scope

- **Network requests and HTTP capture.** Other tools record traffic well.
  This one compares documents you already have, with no credentials and no
  egress.
- **Whole-document schema validation.** Use JSON Schema or OpenAPI validation
  next to this, not instead of it.
- **Judging whether an omission is a vulnerability.** The rule records your
  contract; the finding says the response broke it. What that means for your
  system is your call.
- **Runtime dependencies**, unless a change argues for one in an issue and
  wins the argument. See [architecture.md](architecture.md).

## What would change the order

Real use. A synthetic fixture that `field-echo` checks wrongly, a contract
that cannot be expressed in the current rules, or a CI system whose report
format is missing are all worth more than anything on this page. Open an issue
with the fixture — synthetic, always — and the roadmap will follow the
evidence.
