import io
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import field_echo
from field_echo.cli import main

SECRET = "synthetic-secret-value"


class _Stdin:
    """What sys.stdin looks like to the reader: a binary buffer."""

    def __init__(self, text):
        self.buffer = io.BytesIO(text.encode("utf-8"))


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            value if isinstance(value, str) else json.dumps(value), encoding="utf-8"
        )
        return str(path)

    def run_cli(self, args, stdin=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        patches = [redirect_stdout(stdout), redirect_stderr(stderr)]
        if stdin is not None:
            patches.append(mock.patch.object(sys, "stdin", _Stdin(stdin)))
        for patch in patches:
            patch.__enter__()
        try:
            code = main(args)
        finally:
            for patch in reversed(patches):
                patch.__exit__(None, None, None)
        return code, stdout.getvalue(), stderr.getvalue()

    # -- check ---------------------------------------------------------

    def test_pass(self):
        request = self.write("req.json", {"a": 1})
        response = self.write("res.json", {"a": 1, "id": "server"})
        code, out, err = self.run_cli(["check", request, response])
        self.assertEqual(code, 0)
        self.assertIn("PASS", out)
        self.assertEqual(err, "")

    def test_json_failure_and_sensitive_redaction(self):
        request = self.write("req.json", {"api_key": SECRET, "limit": 1})
        response = self.write("res.json", {"limit": 2})
        code, out, _ = self.run_cli(["check", request, response, "--format", "json"])
        self.assertEqual(code, 1)
        self.assertNotIn(SECRET, out)
        self.assertEqual(len(json.loads(out)["findings"]), 2)

    def test_secret_stays_out_of_every_format(self):
        request = self.write("req.json", {"api_key": SECRET})
        response = self.write("res.json", {})
        for report_format in ("text", "json", "junit", "sarif"):
            with self.subTest(format=report_format):
                code, out, _ = self.run_cli(
                    ["check", request, response, "--format", report_format]
                )
                self.assertEqual(code, 1)
                self.assertNotIn(SECRET, out)
                self.assertIn(
                    "&lt;redacted&gt;" if report_format == "junit" else "<redacted>", out
                )

    def test_redact_all(self):
        request = self.write("req.json", {"note": SECRET})
        response = self.write("res.json", {})
        _, shown, _ = self.run_cli(["check", request, response])
        _, hidden, _ = self.run_cli(["check", request, response, "--redact-all"])
        self.assertIn(SECRET, shown)
        self.assertNotIn(SECRET, hidden)

    def test_warning_and_never_exit_policy(self):
        request = self.write("req.json", {"a": 1})
        response = self.write("res.json", {})
        rules = self.write("rules.json", {"version": 1, "fields": [{
            "request": "a", "response": "a", "check": "equals", "severity": "warning",
        }]})
        base = ["check", request, response, "--rules", rules]
        self.assertEqual(self.run_cli(base)[0], 0)
        self.assertEqual(self.run_cli(base + ["--fail-on", "warning"])[0], 1)
        self.assertEqual(self.run_cli(base + ["--fail-on", "never"])[0], 0)
        errors = ["check", request, response, "--fail-on", "never"]
        code, out, _ = self.run_cli(errors)
        self.assertEqual(code, 0)
        self.assertIn("dropped", out)  # still reported

    def test_rules_with_a_different_response_path(self):
        request = self.write("req.json", {"approver": "user-42", "limit": 10})
        response = self.write("res.json", {"plan": {"limit": 10}})
        rules = self.write("rules.json", {"version": 1, "fields": [
            {"name": "approver", "request": "approver",
             "response": "plan.approver", "check": "equals"},
            {"name": "limit", "request": "limit",
             "response": "plan.limit", "check": "equals"},
        ]})
        code, out, _ = self.run_cli(["check", request, response, "--rules", rules])
        self.assertEqual(code, 1)
        self.assertIn("- [error] dropped approver:", out)
        self.assertIn("(response: plan.approver)", out)

    def test_decimal_digits_are_exact_in_the_json_report(self):
        request = self.write("req.json", '{"amount": 1.10, "rate": 0.123456789012345678901}')
        response = self.write("res.json", '{"amount": 2.20, "rate": 0.5}')
        code, out, _ = self.run_cli(["check", request, response, "--format", "json"])
        self.assertEqual(code, 1)
        self.assertIn("1.10", out)
        self.assertIn("0.123456789012345678901", out)

    def test_junit_and_sarif_are_parseable(self):
        request = self.write("req.json", {"a": 1})
        response = self.write("res.json", {})
        _, junit, _ = self.run_cli(["check", request, response, "--format", "junit"])
        self.assertEqual(ET.fromstring(junit).attrib["failures"], "1")
        _, sarif, _ = self.run_cli(["check", request, response, "--format", "sarif"])
        document = json.loads(sarif)
        self.assertEqual(document["version"], "2.1.0")
        self.assertEqual(document["runs"][0]["results"][0]["ruleId"], "dropped")

    def test_stdin_request_and_response(self):
        response = self.write("res.json", {"a": 1})
        code, out, _ = self.run_cli(["check", "-", response], stdin='{"a": 1}')
        self.assertEqual(code, 0)
        request = self.write("req.json", {"a": 1})
        code, out, _ = self.run_cli(["check", request, "-"], stdin="{}")
        self.assertEqual(code, 1)
        self.assertIn("dropped", out)

    def test_only_one_stdin_input(self):
        code, _, err = self.run_cli(["check", "-", "-"], stdin="{}")
        self.assertEqual(code, 2)
        self.assertIn("only one input", err)
        request = self.write("req.json", {"a": 1})
        code, _, _ = self.run_cli(
            ["check", "-", request, "--rules", "-"], stdin="{}"
        )
        self.assertEqual(code, 2)

    def test_output_file_leaves_stdout_empty(self):
        request = self.write("req.json", {"a": 1})
        response = self.write("res.json", {})
        output = self.root / "report.json"
        code, out, _ = self.run_cli([
            "check", request, response, "--format", "json", "--output", str(output),
        ])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertFalse(json.loads(output.read_text(encoding="utf-8"))["ok"])
        code, _, err = self.run_cli([
            "check", request, response, "--output", str(self.root / "no" / "r.txt"),
        ])
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("field-echo: "))

    def test_bad_inputs_exit_2_without_a_traceback_or_the_document(self):
        request = self.write("req.json", {"a": 1})
        broken = self.write("res.json", '{"a": ' + SECRET + "}")
        duplicate = self.write("dup.json", '{"a": 1, "a": 2}')
        nan = self.write("nan.json", '{"a": NaN}')
        deep = self.write("deep.json", "[" * 101 + "]" * 101)
        bad_rules = self.write("rules.json", {"version": 1, "fields": []})
        attempts = [
            ["check", request, str(self.root / "no.json")],
            ["check", request, broken],
            ["check", request, duplicate],
            ["check", request, nan],
            ["check", request, deep],
            ["check", request, request, "--rules", bad_rules],
        ]
        for args in attempts:
            with self.subTest(args=args[2]):
                code, out, err = self.run_cli(args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertTrue(err.startswith("field-echo: "), err)
                self.assertNotIn("Traceback", err)
                self.assertNotIn(SECRET, err)

    def test_max_bytes(self):
        request = self.write("req.json", {"a": "0123456789"})
        response = self.write("res.json", {"a": "0123456789"})
        code, _, err = self.run_cli(["check", request, response, "--max-bytes", "8"])
        self.assertEqual(code, 2)
        self.assertIn("limit", err)
        self.assertEqual(
            self.run_cli(["check", request, response, "--max-bytes", "1024"])[0], 0
        )
        for value in ("0", "-1", "many"):
            with self.subTest(value=value), self.assertRaises(SystemExit) as caught:
                with redirect_stderr(io.StringIO()):
                    main(["check", request, response, "--max-bytes", value])
            self.assertEqual(caught.exception.code, 2)

    # -- init, validate, version ---------------------------------------

    def test_init_ignore_output_and_stdin(self):
        request = self.write("req.json", {"a": {"b": 1}, "trace": {"id": "x"}})
        code, out, _ = self.run_cli(["init", request, "--ignore", "trace"])
        self.assertEqual(code, 0)
        rules = json.loads(out)
        self.assertEqual(rules["version"], 1)
        self.assertEqual([field["request"] for field in rules["fields"]], ["a.b"])

        output = self.root / "rules.json"
        code, out, _ = self.run_cli(["init", request, "--output", str(output)])
        self.assertEqual((code, out), (0, ""))
        self.assertTrue(json.loads(output.read_text(encoding="utf-8"))["fields"])

        code, out, _ = self.run_cli(["init", "-"], stdin='{"a": 1}')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["fields"][0]["request"], "a")

    def test_validate(self):
        rules = self.write("rules.json", {"version": 1, "fields": [
            {"request": "a", "response": "a", "check": "equals"},
            {"response": "id", "check": "present"},
        ]})
        code, out, _ = self.run_cli(["validate", rules])
        self.assertEqual(code, 0)
        self.assertIn("2 field rule(s)", out)

        for name, document in (
            ("empty.json", {"version": 1, "fields": []}),
            ("unknown.json", {"version": 1, "fields": [
                {"request": "a", "response": "a", "check": "magic"},
            ]}),
            ("broken.json", "{"),
        ):
            with self.subTest(name=name):
                code, _, err = self.run_cli(["validate", self.write(name, document)])
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith("field-echo: "))
        self.assertEqual(self.run_cli(["validate", "-"], stdin=json.dumps(
            {"version": 1, "fields": [{"response": "id", "check": "present"}]}
        ))[0], 0)

    def test_version(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit) as caught:
            main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertEqual(stdout.getvalue().strip(), f"field-echo {field_echo.__version__}")

    # -- batch -----------------------------------------------------------

    def make_batch(self, directory="cases"):
        self.write(f"{directory}/plan-req.json", {"approver": "user-42", "limit": 10})
        self.write(f"{directory}/plan-res.json", {"plan": {"limit": 10}})
        self.write(f"{directory}/plan-rules.json", {"version": 1, "fields": [
            {"name": "approver", "request": "approver",
             "response": "plan.approver", "check": "equals"},
        ]})
        self.write(f"{directory}/invoice-req.json", {"total": 5})
        self.write(f"{directory}/invoice-res.json", {"total": 5, "id": "i1"})
        return self.write(f"{directory}/manifest.json", {"cases": [
            {"name": "plans", "request": "plan-req.json",
             "response": "plan-res.json", "rules": "plan-rules.json"},
            {"request": "invoice-req.json", "response": "invoice-res.json"},
        ]})

    def test_batch_paths_are_relative_to_the_manifest(self):
        manifest = self.make_batch()
        # The cwd is somewhere else entirely; only manifest-relative
        # paths can find these files.
        code, out, _ = self.run_cli(["batch", manifest])
        self.assertEqual(code, 1)
        self.assertIn("plans: FAIL (1 finding(s))", out)
        self.assertIn("invoice-res.json: PASS", out)  # default name
        self.assertIn("Summary: 1/2 case(s) passed", out)

    def test_batch_formats_thresholds_and_output(self):
        manifest = self.make_batch()
        code, out, _ = self.run_cli(["batch", manifest, "--format", "json"])
        self.assertEqual(code, 1)
        document = json.loads(out)
        self.assertFalse(document["ok"])
        self.assertEqual([case["name"] for case in document["cases"]],
                         ["plans", "invoice-res.json"])
        self.assertEqual(self.run_cli(["batch", manifest, "--fail-on", "never"])[0], 0)

        output = self.root / "junit.xml"
        code, out, _ = self.run_cli(
            ["batch", manifest, "--format", "junit", "--output", str(output)]
        )
        self.assertEqual((code, out), (1, ""))
        root = ET.fromstring(output.read_text(encoding="utf-8"))
        self.assertEqual(root.attrib["tests"], "2")
        self.assertEqual(root.attrib["failures"], "1")

        _, sarif, _ = self.run_cli(["batch", manifest, "--format", "sarif"])
        results = json.loads(sarif)["runs"][0]["results"]
        self.assertEqual(results[0]["properties"]["case"], "plans")

    def test_batch_manifest_from_stdin_is_relative_to_the_cwd(self):
        self.write("req.json", {"a": 1})
        self.write("res.json", {"a": 1})
        manifest = json.dumps({"cases": [
            {"name": "here", "request": "req.json", "response": "res.json"},
        ]})
        previous = os.getcwd()
        os.chdir(self.root)
        try:
            code, out, _ = self.run_cli(["batch", "-"], stdin=manifest)
        finally:
            os.chdir(previous)
        self.assertEqual(code, 0)
        self.assertIn("here: PASS", out)

    def test_batch_broken_case_fails_the_run_by_name(self):
        self.write("req.json", {"a": 1})
        self.write("res.json", {"a": 1})
        manifest = self.write("manifest.json", {"cases": [
            {"name": "fine", "request": "req.json", "response": "res.json"},
            {"name": "gone", "request": "req.json", "response": "missing.json"},
        ]})
        code, out, err = self.run_cli(["batch", manifest])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("gone", err)

    def test_manifest_validation_is_strict(self):
        self.write("req.json", {"a": 1})
        self.write("res.json", {"a": 1})
        good = {"request": "req.json", "response": "res.json"}
        manifests = {
            "not an object": [],
            "unknown manifest key": {"cases": [good], "extra": True},
            "cases missing": {},
            "cases empty": {"cases": []},
            "cases not a list": {"cases": good},
            "case not an object": {"cases": ["req.json"]},
            "unknown case key": {"cases": [dict(good, rulez="r.json")]},
            "response missing": {"cases": [{"request": "req.json"}]},
            "path not a string": {"cases": [dict(good, response=7)]},
            "path empty": {"cases": [dict(good, response="")]},
            "name not a string": {"cases": [dict(good, name=7)]},
            "rules not a string": {"cases": [dict(good, rules=None)]},
        }
        for label, document in manifests.items():
            with self.subTest(label=label):
                manifest = self.write("manifest.json", document)
                code, out, err = self.run_cli(["batch", manifest])
                self.assertEqual(code, 2, err)
                self.assertEqual(out, "")
                self.assertTrue(err.startswith("field-echo: "), err)

    def test_batch_rejects_a_second_stdin(self):
        manifest = json.dumps({"cases": [
            {"request": "-", "response": "res.json"},
        ]})
        code, _, err = self.run_cli(["batch", "-"], stdin=manifest)
        self.assertEqual(code, 2)
        self.assertIn("only one input", err)


if __name__ == "__main__":
    unittest.main()
