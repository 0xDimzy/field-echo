# Batch example

Synthetic fixtures: one manifest, two cases sharing one rules file. Paths in
`manifest.json` are relative to the manifest, not to the directory you run
the command from.

- `passing plan` — approver, limit, and currency all survive.
- `dropped approver` — the response is marked ready but the approver is gone.

```bash
field-echo batch examples/batch/manifest.json
```

Expected: the failing case is reported and the command exits `1`. The batch
is deliberately not green; a batch example that only passes would not show
what a failure looks like. See [../../docs/cli.md](../../docs/cli.md) and
[../../docs/recipes.md](../../docs/recipes.md).
