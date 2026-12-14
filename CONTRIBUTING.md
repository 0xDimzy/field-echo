# Contributing

Issues and pull requests are welcome.

- Use synthetic JSON fixtures. Never include credentials, personal data, or
  private responses from a service.
- Keep the tool local and dependency-free unless a change has a clear reason
  not to.
- Add a test for behaviour changes and update the README when the rules or CLI
  change.

Run the tests with:

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
