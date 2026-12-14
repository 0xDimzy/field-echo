# Wildcard example

Synthetic fixture, both wildcard pairing modes in one rules file:

- `items[*].limit` against `plan.items[*].limit` pairs items by equal
  captures, so the second item is checked against the second item. Its limit
  was raised from `50.00` to `500`, and that is the finding.
- The concrete request path `currency` against `plan.items[*].currency` is
  applied to every item. Both items are still in `USD`, so it passes.

```bash
field-echo check examples/wildcard/request.json examples/wildcard/response.json \
  --rules examples/wildcard/rules.json
```

Expected: one finding, for the second item's limit, and exit code `1`.
See [../../docs/rules.md](../../docs/rules.md) for the pairing rules.
