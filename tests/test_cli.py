import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from field_echo.cli import main


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return str(path)

    def run_cli(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_json_failure_and_sensitive_redaction(self):
        request = self.write("req.json", {"api_key": "do-not-print", "limit": 1})
        response = self.write("res.json", {"limit": 2})
        code, out, _ = self.run_cli(["check", request, response, "--format", "json"])
        self.assertEqual(code, 1)
        self.assertNotIn("do-not-print", out)
        self.assertEqual(len(json.loads(out)["findings"]), 2)

    def test_pass(self):
        request = self.write("req.json", {"a": 1})
        response = self.write("res.json", {"a": 1, "id": "server"})
        code, out, _ = self.run_cli(["check", request, response])
        self.assertEqual(code, 0)
        self.assertIn("PASS", out)

    def test_warning_exit_policy(self):
        request = self.write("req.json", {"a": 1})
        response = self.write("res.json", {})
        rules = self.write("rules.json", {"fields": [{
            "request": "a", "response": "a", "severity": "warning"
        }]})
        self.assertEqual(self.run_cli(["check", request, response, "--rules", rules])[0], 0)
        self.assertEqual(
            self.run_cli([
                "check", request, response, "--rules", rules, "--fail-on", "warning"
            ])[0],
            1,
        )

    def test_init_and_bad_input(self):
        request = self.write("req.json", {"a": {"b": 1}})
        code, out, _ = self.run_cli(["init", request])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["fields"][0]["request"], "a.b")
        self.assertEqual(self.run_cli(["check", request, str(self.root / "no.json")])[0], 2)


if __name__ == "__main__":
    unittest.main()
