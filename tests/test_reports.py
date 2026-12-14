import json
import unittest
import xml.etree.ElementTree as ET
from decimal import Decimal

import field_echo
from field_echo.core import MISSING, Finding
from field_echo.jsonio import parse_json
from field_echo.reports import (
    CaseResult,
    failed,
    render_json,
    render_junit,
    render_report,
    render_sarif,
    render_text,
)

SECRET = "synthetic-secret-value"


def finding(**overrides):
    values = {
        "code": "dropped",
        "field": "approver",
        "request_path": "approver",
        "response_path": "plan.approver",
        "severity": "error",
        "message": "the ruled field is missing from the response",
        "expected": "user-42",
    }
    values.update(overrides)
    return Finding(**values)


def changed(**overrides):
    values = {
        "code": "changed",
        "field": "limit",
        "request_path": "limit",
        "response_path": "plan.limit",
        "message": "the response value does not satisfy 'equals'",
        "expected": 10,
        "actual": 100,
    }
    values.update(overrides)
    return finding(**values)


ALL_RENDERERS = {
    "text": render_text,
    "json": render_json,
    "junit": render_junit,
    "sarif": render_sarif,
}


class ThresholdTests(unittest.TestCase):
    def test_failed_thresholds(self):
        warning = finding(severity="warning")
        self.assertFalse(failed([], "warning"))
        self.assertFalse(failed([warning], "error"))
        self.assertTrue(failed([warning], "warning"))
        self.assertTrue(failed([finding()], "error"))
        self.assertFalse(failed([finding()], "never"))
        with self.assertRaises(ValueError):
            failed([], "sometimes")

    def test_case_ok(self):
        self.assertTrue(CaseResult("a", [finding(severity="warning")]).ok("error"))
        self.assertFalse(CaseResult("a", [finding()]).ok("error"))


class TextTests(unittest.TestCase):
    def test_single_unnamed_case_keeps_the_original_shape(self):
        self.assertEqual(
            render_text([CaseResult("", [])], "error"),
            "PASS: every ruled field is present and unchanged\n",
        )
        text = render_text([CaseResult("", [finding(), changed()])], "error")
        self.assertTrue(text.startswith("FAIL: 2 finding(s)\n"))
        self.assertIn(
            "- [error] dropped approver: the ruled field is missing from the "
            "response (response: plan.approver)",
            text,
        )
        self.assertIn('  expected: "user-42"', text)
        self.assertIn("  actual: 100", text)

    def test_warning_and_never_headlines(self):
        warning = [CaseResult("", [finding(severity="warning")])]
        self.assertTrue(render_text(warning, "error").startswith("PASS WITH WARNINGS:"))
        self.assertTrue(render_text(warning, "warning").startswith("FAIL:"))
        errors = [CaseResult("", [finding()])]
        self.assertTrue(render_text(errors, "never").startswith("PASS WITH FINDINGS:"))

    def test_named_cases_get_headings_and_a_summary(self):
        text = render_text(
            [
                CaseResult("plans", [finding()]),
                CaseResult("invoices", []),
                CaseResult("notes", [finding(severity="warning")]),
            ],
            "error",
        )
        self.assertIn("plans: FAIL (1 finding(s))", text)
        self.assertIn("invoices: PASS", text)
        self.assertIn("notes: PASS WITH WARNINGS (1 finding(s))", text)
        self.assertIn(
            "Summary: 2/3 case(s) passed, 2 finding(s) (1 error(s), 1 warning(s))",
            text,
        )


class RedactionTests(unittest.TestCase):
    def assert_hidden_everywhere(self, cases, **kwargs):
        for name, render in ALL_RENDERERS.items():
            with self.subTest(format=name):
                text = render(cases, "error", **kwargs)
                self.assertNotIn(SECRET, text)
                # XML escapes the angle brackets, as it should.
                self.assertIn("&lt;redacted&gt;" if name == "junit" else "<redacted>", text)

    def test_sensitive_names_and_paths(self):
        for label in (
            "password", "passwd", "client_secret", "accessToken", "Authorization",
            "api_key", "apiKey", "api key", "private-key", "cookie",
            "credentials", "sessionId",
        ):
            with self.subTest(label=label):
                cases = [CaseResult("", [finding(field=label, expected=SECRET)])]
                self.assertNotIn(SECRET, render_text(cases, "error"))
        by_path = [CaseResult("", [finding(response_path="auth.token", expected=SECRET)])]
        self.assert_hidden_everywhere(by_path)

    def test_rule_redact_flag_and_redact_all(self):
        flagged = [CaseResult("", [changed(expected=SECRET, actual="other", redact=True)])]
        self.assert_hidden_everywhere(flagged)
        ordinary = [CaseResult("", [changed(expected=SECRET, actual="other")])]
        self.assert_hidden_everywhere(ordinary, redact_all=True)
        self.assertIn(SECRET, render_text(ordinary, "error"))  # not hidden by default

    def test_sensitive_keys_nested_in_a_value(self):
        cases = [CaseResult("", [changed(
            field="user", request_path="user", response_path="user",
            expected={"name": "a", "password": SECRET},
            actual={"name": "b", "tokens": [SECRET]},
        )])]
        self.assert_hidden_everywhere(cases)
        self.assertIn('"name": "a"', render_text(cases, "error"))


class JsonTests(unittest.TestCase):
    def test_single_shape_is_the_original_one(self):
        document = json.loads(render_json([CaseResult("", [finding()])], "error", single=True))
        self.assertEqual(set(document), {"ok", "findings"})
        self.assertFalse(document["ok"])
        self.assertEqual(document["findings"][0]["code"], "dropped")
        self.assertNotIn("actual", document["findings"][0])

    def test_grouped_shape_and_overall_ok(self):
        document = json.loads(render_json(
            [CaseResult("a", []), CaseResult("b", [finding(severity="warning")])],
            "error",
        ))
        self.assertTrue(document["ok"])
        self.assertEqual([case["name"] for case in document["cases"]], ["a", "b"])
        self.assertEqual([case["ok"] for case in document["cases"]], [True, True])

    def test_decimal_values_keep_their_digits(self):
        cases = [CaseResult("", [changed(
            expected=Decimal("1.10"), actual=Decimal("0.123456789012345678901")
        )])]
        text = render_json(cases, "error", single=True)
        self.assertIn("1.10", text)
        self.assertIn("0.123456789012345678901", text)
        document = parse_json(text)
        self.assertEqual(str(document["findings"][0]["expected"]), "1.10")


class JunitTests(unittest.TestCase):
    def test_structure_and_counts(self):
        text = render_junit(
            [CaseResult("plans", [finding(), changed()]), CaseResult("invoices", [])],
            "error",
        )
        root = ET.fromstring(text)
        self.assertEqual(root.tag, "testsuites")
        self.assertEqual(root.attrib["tests"], "3")
        self.assertEqual(root.attrib["failures"], "2")
        suite = root.find("testsuite")
        self.assertEqual(suite.attrib["name"], "field-echo")
        cases = suite.findall("testcase")
        self.assertEqual([case.attrib["classname"] for case in cases],
                         ["plans", "plans", "invoices"])
        failure = cases[0].find("failure")
        self.assertEqual(failure.attrib["type"], "dropped")
        self.assertIn("response: plan.approver", failure.text)
        self.assertIsNone(cases[2].find("failure"))

    def test_below_threshold_is_not_a_failure(self):
        root = ET.fromstring(render_junit(
            [CaseResult("a", [finding(severity="warning")])], "error"
        ))
        self.assertEqual(root.attrib["failures"], "0")
        testcase = root.find("testsuite/testcase")
        self.assertIsNone(testcase.find("failure"))
        self.assertIn("warning", testcase.find("system-out").text)

    def test_escaping_and_unrepresentable_characters(self):
        text = render_junit([CaseResult('a & <b> "c"', [finding(
            field="x<y", message='bad & "quoted" \x01', expected="</failure>",
        )])], "error")
        root = ET.fromstring(text)  # parses, so the escaping held
        testcase = root.find("testsuite/testcase")
        self.assertEqual(testcase.attrib["classname"], 'a & <b> "c"')
        self.assertIn("</failure>", testcase.find("failure").text)

    def test_repeated_findings_get_distinct_names(self):
        root = ET.fromstring(render_junit(
            [CaseResult("a", [finding(), finding()])], "error"
        ))
        names = [case.attrib["name"] for case in root.findall("testsuite/testcase")]
        self.assertEqual(len(set(names)), 2)


class SarifTests(unittest.TestCase):
    def test_structure(self):
        document = json.loads(render_sarif(
            [CaseResult("plans", [finding(), changed(severity="warning")])], "error"
        ))
        self.assertEqual(document["version"], "2.1.0")
        self.assertIn("$schema", document)
        run = document["runs"][0]
        driver = run["tool"]["driver"]
        self.assertEqual(driver["name"], "field-echo")
        self.assertEqual(driver["version"], field_echo.__version__)
        self.assertEqual(
            driver["informationUri"], "https://github.com/0xDimzy/field-echo"
        )
        self.assertEqual([rule["id"] for rule in driver["rules"]], ["changed", "dropped"])
        for rule in driver["rules"]:
            self.assertTrue(rule["shortDescription"]["text"])

        results = run["results"]
        self.assertEqual([result["ruleId"] for result in results], ["dropped", "changed"])
        self.assertEqual([result["level"] for result in results], ["error", "warning"])
        location = results[0]["locations"][0]
        self.assertEqual(
            location["logicalLocations"][0]["fullyQualifiedName"], "plan.approver"
        )
        self.assertNotIn("physicalLocation", location)  # no invented file/line
        self.assertEqual(results[0]["properties"]["case"], "plans")
        self.assertEqual(results[0]["properties"]["field"], "approver")
        self.assertIn("approver", results[0]["message"]["text"])

    def test_clean_run_has_no_results(self):
        document = json.loads(render_sarif([CaseResult("a", [])], "error"))
        self.assertEqual(document["runs"][0]["results"], [])
        self.assertEqual(document["runs"][0]["tool"]["driver"]["rules"], [])

    def test_missing_values_are_omitted_not_invented(self):
        bare = finding(expected=MISSING)
        document = json.loads(render_sarif([CaseResult("", [bare])], "error"))
        properties = document["runs"][0]["results"][0]["properties"]
        self.assertNotIn("expected", properties)
        self.assertNotIn("case", properties)


class DispatchAndPluginTests(unittest.TestCase):
    def test_render_report_rejects_unknown_formats(self):
        with self.assertRaises(ValueError):
            render_report([CaseResult("", [])], "yaml", "error")

    def test_pytest_checker_logic_without_pytest(self):
        from field_echo.pytest_plugin import _checker

        check = _checker()
        self.assertEqual(check({"a": 1}, {"a": 1, "id": "server"}), [])
        with self.assertRaises(AssertionError):
            check({"a": 1}, {})
        rules = {"version": 1, "fields": [{
            "request": "a", "response": "a", "check": "equals", "severity": "warning",
        }]}
        self.assertEqual(len(check({"a": 1}, {}, rules)), 1)  # below threshold
        with self.assertRaises(AssertionError):
            check({"a": 1}, {}, rules, fail_on="warning")

    def test_pytest_fixture_is_registered_when_pytest_exists(self):
        try:
            import pytest  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("pytest is not installed in this environment")
        from field_echo import pytest_plugin

        self.assertTrue(hasattr(pytest_plugin, "assert_field_echo"))


if __name__ == "__main__":
    unittest.main()
