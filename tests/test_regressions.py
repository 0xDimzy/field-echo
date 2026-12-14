"""Adversarial regressions: inputs that used to crash, hang, or pass wrongly."""

import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path

from field_echo import (
    Finding,
    RuleError,
    check_contract,
    get_path,
    resolve_path,
    validate_rules,
)
from field_echo.cli import main
from field_echo.jsonio import dumps_json, parse_json
from field_echo.reports import CaseResult, render_junit, render_text


def one(field, request=None, response=None):
    return check_contract(request or {}, response or {}, {"fields": [field]})


def codes(findings):
    return [item.code for item in findings]


class ToleranceTests(unittest.TestCase):
    field = {"request": "amount", "response": "amount", "check": "number_equals"}

    def test_a_difference_just_over_the_tolerance_is_not_rounded_into_it(self):
        # 1e100 - (-1) rounds back to 1e100 at ordinary Decimal precision,
        # which used to call this "within" a tolerance of 1e100.
        field = dict(self.field, tolerance="1e100")
        self.assertEqual(
            codes(one(field, {"amount": Decimal("1e100")}, {"amount": -1})),
            ["changed"],
        )
        self.assertEqual(one(field, {"amount": Decimal("1e100")}, {"amount": 0}), [])

    def test_an_exact_boundary_wider_than_any_fixed_precision(self):
        exact = "9" * 20000  # 1e20000 - 1, spelled out
        self.assertEqual(
            one(dict(self.field, tolerance=exact), {"amount": Decimal("1e20000")},
                {"amount": 1}),
            [],
        )
        self.assertEqual(
            codes(one(dict(self.field, tolerance="9" * 19999 + "8"),
                      {"amount": Decimal("1e20000")}, {"amount": 1})),
            ["changed"],
        )

    def test_extreme_exponents_and_negative_zero(self):
        for text in ("1e999999999", "1e-999999999"):
            with self.subTest(text=text):
                self.assertEqual(
                    one(dict(self.field, tolerance=text), {"amount": Decimal(text)},
                        {"amount": 0}),
                    [],
                )
                self.assertEqual(
                    codes(one(dict(self.field, tolerance=0), {"amount": Decimal(text)},
                              {"amount": 0})),
                    ["changed"],
                )
        self.assertEqual(one(self.field, {"amount": Decimal("-0.0")}, {"amount": 0}), [])


class HugeNumberTests(unittest.TestCase):
    def test_an_integer_past_the_int_string_limit_stays_exact(self):
        digits = "9" * 5000
        self.assertEqual(parse_json(digits), Decimal(digits))
        self.assertEqual(dumps_json(parse_json(digits)), digits)
        self.assertEqual(parse_json("-" + digits), Decimal("-" + digits))
        self.assertEqual(parse_json("42"), 42)
        self.assertIsInstance(parse_json("42"), int)

    def test_dumps_json_writes_a_huge_python_int(self):
        text = dumps_json(10**5000 + 12345)
        self.assertEqual(len(text), 5001)
        self.assertTrue(text.startswith("1000"))
        self.assertTrue(text.endswith("12345"))
        self.assertEqual(Decimal(text), Decimal(10**5000 + 12345))
        self.assertTrue(dumps_json(-(10**5000)).startswith("-1000"))

    def test_decimal_exponents_render_as_small_valid_json(self):
        for value in (Decimal("1e999999"), Decimal("1.2300e-999999"), Decimal("-0.0")):
            with self.subTest(value=value):
                text = dumps_json(value)
                self.assertLess(len(text), 30)
                self.assertEqual(parse_json(text), value)

    def test_dumps_json_refuses_absurd_nesting_clearly(self):
        value = 1
        for _ in range(2000):
            value = [value]
        with self.assertRaises(ValueError):
            dumps_json(value, indent=None)


class PathEdgeTests(unittest.TestCase):
    def test_an_absurd_index_is_a_rule_error_or_a_miss_not_a_traceback(self):
        with self.assertRaises(RuleError):
            resolve_path({"a": [1]}, "a[" + "9" * 5000 + "]")
        self.assertEqual(resolve_path([1], "/" + "9" * 5000), [])
        # Leading zeros are not length: this is still index 1.
        self.assertEqual(get_path({"a": [1, 2]}, "a[" + "0" * 5000 + "1]"), 2)

    def test_a_string_capture_never_pairs_with_an_index(self):
        findings = one({"request": "i.*", "response": "i.*"},
                       {"i": {"0": 5}}, {"i": [5]})
        self.assertEqual(codes(findings), ["dropped"])

    def test_rendered_concrete_paths_read_back(self):
        document = {"a.b": [{"0": 7}], "": 1, "*": 2, "$x": 3}
        for match in resolve_path(document, "*"):
            self.assertEqual(get_path(document, match.path), match.value)
        self.assertEqual(get_path(document, "/a.b/0/0"), 7)


class LimitAndValidationTests(unittest.TestCase):
    def test_unordered_equals_refuses_an_oversized_pairing(self):
        field = {"request": "a", "response": "a", "check": "unordered_equals"}
        with self.assertRaisesRegex(ValueError, "500"):
            one(field, {"a": [1] * 501}, {"a": [1] * 501})
        # Different lengths need no pairing, so they stay a plain finding.
        self.assertEqual(codes(one(field, {"a": [1] * 900}, {"a": [1] * 901})),
                         ["changed"])
        self.assertEqual(one(field, {"a": list(range(50))},
                             {"a": list(reversed(range(50)))}), [])

    def test_options_that_would_do_nothing_are_rejected(self):
        bad = [
            {"response": "a", "expected": 1, "check": "number_equals",
             "coerce": ["numeric_strings"]},
            {"response": "a", "expected": "x", "check": "matches",
             "coerce": ["numeric_strings"]},
            {"response": "a", "expected": "string", "check": "type_is",
             "coerce": ["numeric_strings"]},
            {"response": "a", "expected": "string", "check": "type_is",
             "normalize": ["strip"]},
        ]
        for field in bad:
            with self.subTest(field=field), self.assertRaises(RuleError):
                validate_rules({"fields": [field]})

    def test_non_string_object_keys_are_not_json(self):
        with self.assertRaises(ValueError):
            one({"response": "a", "expected": {1: 1}}, {}, {"a": {True: 1}})

    def test_present_and_absent_may_carry_neither_side(self):
        for field in ({"response": "a", "check": "present"},
                      {"response": "a", "check": "absent"},
                      {"response": "a", "check": "absent", "request": "a"}):
            validate_rules({"fields": [field]})
        # The schema must not re-impose a blanket request/expected XOR.
        schema = json.loads(
            (Path(__file__).parent.parent / "schemas" / "rules.schema.json")
            .read_text(encoding="utf-8")
        )
        self.assertNotIn("oneOf", schema["$defs"]["field"])


class ReportEdgeTests(unittest.TestCase):
    def test_junit_names_stay_distinct_even_against_a_crafted_suffix(self):
        findings = [
            Finding("changed", "x", None, "a", "error", "m"),
            Finding("changed", "x", None, "a", "error", "m"),
            Finding("changed", "x", None, "a) (2", "error", "m"),
        ]
        root = ET.fromstring(render_junit([CaseResult("c", findings)], "error"))
        names = [item.get("name") for item in root.iter("testcase")]
        self.assertEqual(len(names), len(set(names)))

    def test_a_cyclic_api_value_is_an_error_not_a_hang(self):
        cycle = {}
        cycle["self"] = cycle
        findings = one({"response": "a", "check": "absent"}, {}, {"a": cycle})
        with self.assertRaises(ValueError):
            render_text([CaseResult("", findings)], "error")


class CliEdgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, value):
        path = self.root / name
        path.write_text(value if isinstance(value, str) else json.dumps(value),
                        encoding="utf-8")
        return str(path)

    def run_cli(self, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_broken_inputs_exit_2_without_a_traceback(self):
        huge = self.write("huge.json", "9" * 5000)
        plain = self.write("plain.json", {"a": 1})
        rules = self.write("rules.json",
                           {"fields": [{"response": "a", "check": "present"}]})
        code, _, err = self.run_cli(["check", huge, plain, "--rules", rules])
        self.assertEqual(code, 0, err)  # an exact Decimal, not a crash

        absurd = self.write(
            "absurd.json",
            {"fields": [{"response": "a[" + "9" * 5000 + "]", "check": "present"}]},
        )
        code, _, err = self.run_cli(["validate", absurd])
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", err)

        big = self.write("big.json", {"a": [1] * 501})
        unordered = self.write(
            "unordered.json",
            {"fields": [{"request": "a", "response": "a",
                         "check": "unordered_equals"}]},
        )
        code, _, err = self.run_cli(["check", big, big, "--rules", unordered])
        self.assertEqual(code, 2)
        self.assertIn("500", err)

    def test_init_refuses_to_write_empty_rules(self):
        request = self.write("req.json", {"a": 1})
        code, out, err = self.run_cli(["init", request, "--ignore", "a"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("ignored", err)

    def test_init_and_validate_accept_max_bytes(self):
        request = self.write("req.json", {"a": 1})
        rules = self.write("rules.json",
                           {"fields": [{"response": "a", "check": "present"}]})
        self.assertEqual(self.run_cli(["init", request, "--max-bytes", "4"])[0], 2)
        self.assertEqual(self.run_cli(["validate", rules, "--max-bytes", "4"])[0], 2)
        self.assertEqual(self.run_cli(["validate", rules, "--max-bytes", "4096"])[0], 0)

    def test_an_empty_output_name_is_an_error_not_stdout(self):
        plain = self.write("plain.json", {"a": 1})
        code, out, _ = self.run_cli(["check", plain, plain, "--output", ""])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")


if __name__ == "__main__":
    unittest.main()
