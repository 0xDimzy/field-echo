import math
import unittest
from decimal import Decimal

from field_echo import RuleError, check_contract, validate_rules


def one(field, request=None, response=None):
    return check_contract(request or {}, response or {}, {"fields": [field]})


def codes(findings):
    return [item.code for item in findings]


class EqualsTests(unittest.TestCase):
    def test_strict_json_types_all_the_way_down(self):
        self.assertEqual(codes(check_contract({"a": [True]}, {"a": [1]})), ["changed"])
        self.assertEqual(codes(check_contract({"a": {"b": "1"}}, {"a": {"b": 1}})),
                         ["changed"])
        self.assertEqual(check_contract({"a": None}, {"a": None}), [])
        self.assertEqual(codes(check_contract({"a": None}, {"a": 0})), ["changed"])

    def test_numbers_compare_as_exact_decimals(self):
        self.assertEqual(check_contract({"a": 1}, {"a": Decimal("1.0")}), [])
        self.assertEqual(check_contract({"a": 0.1}, {"a": Decimal("0.1")}), [])
        # A float would round this away; a Decimal must not.
        self.assertEqual(
            codes(check_contract({"a": Decimal("1.0000000000000001")}, {"a": 1})),
            ["changed"],
        )

    def test_non_finite_numbers_are_never_equal(self):
        for value in (math.inf, math.nan, Decimal("Infinity")):
            with self.subTest(value=value):
                self.assertEqual(codes(check_contract({"a": value}, {"a": value})),
                                 ["changed"])


class NumberEqualsTests(unittest.TestCase):
    field = {"request": "amount", "response": "amount", "check": "number_equals"}

    def test_int_decimal_string_and_float_forms(self):
        self.assertEqual(one(self.field, {"amount": "250.00"}, {"amount": 250}), [])
        self.assertEqual(one(self.field, {"amount": Decimal("2.50")}, {"amount": 2.5}), [])
        self.assertEqual(codes(one(self.field, {"amount": 1}, {"amount": "1.1"})), ["changed"])

    def test_bools_and_words_are_not_numbers(self):
        self.assertEqual(codes(one(self.field, {"amount": 1}, {"amount": True})), ["changed"])
        self.assertEqual(codes(one(self.field, {"amount": 1}, {"amount": "one"})), ["changed"])
        self.assertEqual(codes(one(self.field, {"amount": 1}, {"amount": math.inf})),
                         ["changed"])

    def test_tolerance_boundary_is_inclusive(self):
        field = dict(self.field, tolerance="0.05")
        self.assertEqual(one(field, {"amount": Decimal("10")}, {"amount": Decimal("10.05")}),
                         [])
        self.assertEqual(
            codes(one(field, {"amount": Decimal("10")}, {"amount": Decimal("10.0501")})),
            ["changed"],
        )
        self.assertEqual(one(dict(self.field, tolerance=0), {"amount": 1}, {"amount": "1.0"}),
                         [])

    def test_tolerance_keeps_high_precision(self):
        actual = Decimal("1." + "0" * 30 + "1")  # 1 + 1e-31
        self.assertEqual(
            one(dict(self.field, tolerance=Decimal("1e-31")), {"amount": 1},
                {"amount": actual}),
            [],
        )
        self.assertEqual(
            codes(one(dict(self.field, tolerance=Decimal("1e-32")), {"amount": 1},
                      {"amount": actual})),
            ["changed"],
        )


class CollectionTests(unittest.TestCase):
    def test_contains_list_dict_and_substring(self):
        field = {"request": "want", "response": "got", "check": "contains"}
        self.assertEqual(one(field, {"want": "admin"}, {"got": ["admin"]}), [])
        self.assertEqual(one(field, {"want": "usd"}, {"got": {"usd": 1}}), [])
        self.assertEqual(one(field, {"want": "ready"}, {"got": "state: ready now"}), [])
        self.assertEqual(codes(one(field, {"want": 1}, {"got": [True]})), ["changed"])
        self.assertEqual(codes(one(field, {"want": 1}, {"got": 1})), ["changed"])

    def test_unordered_equals_counts_duplicates_and_nesting(self):
        field = {"request": "a", "response": "a", "check": "unordered_equals"}
        self.assertEqual(one(field, {"a": [1, 2, 2, {"x": [3]}]},
                             {"a": [{"x": [3]}, 2, 1, 2]}), [])
        self.assertEqual(codes(one(field, {"a": [1, 2, 2]}, {"a": [1, 1, 2]})), ["changed"])
        self.assertEqual(codes(one(field, {"a": [1]}, {"a": "1"})), ["changed"])
        self.assertEqual(codes(one(field, {"a": "x"}, {"a": ["x"]})), ["changed"])

    def test_unordered_coercion_is_not_greedy(self):
        # "1" == 1 == "1.0" but "1" != "1.0", so only one pairing works.
        field = {"response": "a", "expected": [1, "1"], "check": "unordered_equals",
                 "coerce": ["numeric_strings"]}
        self.assertEqual(one(field, response={"a": ["1", "1.0"]}), [])

    def test_one_of_literal_and_request_list(self):
        field = {"response": "state", "expected": ["ready", "done"], "check": "one_of"}
        self.assertEqual(one(field, response={"state": "done"}), [])
        self.assertEqual(codes(one(field, response={"state": "draft"})), ["changed"])
        from_request = {"request": "allowed", "response": "state", "check": "one_of"}
        self.assertEqual(one(from_request, {"allowed": [1, 2]}, {"state": 2}), [])
        self.assertEqual(codes(one(from_request, {"allowed": [1, 2]}, {"state": True})),
                         ["changed"])
        self.assertEqual(codes(one(from_request, {"allowed": "ready"}, {"state": "ready"})),
                         ["changed"])


class TypeAndPatternTests(unittest.TestCase):
    def test_type_is_every_name(self):
        cases = [
            ("null", None, 0), ("boolean", True, 1), ("string", "x", 1),
            ("array", [], {}), ("object", {}, []), ("number", 2.5, "2.5"),
            ("integer", 2, 2.5),
        ]
        for name, good, bad in cases:
            field = {"response": "a", "expected": name, "check": "type_is"}
            with self.subTest(name=name):
                self.assertEqual(one(field, response={"a": good}), [])
                self.assertEqual(codes(one(field, response={"a": bad})), ["changed"])

    def test_type_is_number_and_integer_edges(self):
        integer = {"response": "a", "expected": "integer", "check": "type_is"}
        number = {"response": "a", "expected": "number", "check": "type_is"}
        self.assertEqual(one(integer, response={"a": Decimal("2.0")}), [])
        self.assertEqual(codes(one(integer, response={"a": 2.0})), ["changed"])
        self.assertEqual(codes(one(integer, response={"a": True})), ["changed"])
        self.assertEqual(codes(one(number, response={"a": True})), ["changed"])
        self.assertEqual(codes(one(number, response={"a": math.nan})), ["changed"])

    def test_matches_is_a_full_match_on_strings(self):
        field = {"response": "code", "expected": r"[A-Z]{3}-[0-9]+", "check": "matches"}
        self.assertEqual(one(field, response={"code": "USD-42"}), [])
        self.assertEqual(codes(one(field, response={"code": "xUSD-42"})), ["changed"])
        self.assertEqual(codes(one(field, response={"code": 42})), ["changed"])

    def test_matches_normalizes_the_actual_value_only(self):
        field = {"response": "code", "expected": "[a-z]+", "check": "matches",
                 "normalize": ["strip", "casefold"]}
        self.assertEqual(one(field, response={"code": "  ABC "}), [])


class NormalizeAndCoerceTests(unittest.TestCase):
    def test_normalize_reaches_nested_values_but_not_keys(self):
        field = {"request": "a", "response": "a", "normalize": ["strip", "casefold"]}
        self.assertEqual(one(field, {"a": {"code": [" USD "]}}, {"a": {"code": ["usd"]}}), [])
        self.assertEqual(codes(one(field, {"a": {"Code": "usd"}}, {"a": {"code": "USD"}})),
                         ["changed"])

    def test_numeric_strings_only_when_asked(self):
        plain = {"request": "a", "response": "a"}
        coerced = dict(plain, coerce=["numeric_strings"])
        self.assertEqual(codes(one(plain, {"a": "1.50"}, {"a": Decimal("1.5")})), ["changed"])
        self.assertEqual(one(coerced, {"a": "1.50"}, {"a": Decimal("1.5")}), [])
        self.assertEqual(one(coerced, {"a": [1]}, {"a": ["1.0"]}), [])
        # Exactly numeric: padding needs normalize, words never coerce.
        self.assertEqual(codes(one(coerced, {"a": " 1 "}, {"a": 1})), ["changed"])
        self.assertEqual(one(dict(coerced, normalize=["strip"]), {"a": " 1 "}, {"a": 1}), [])
        self.assertEqual(codes(one(coerced, {"a": "1_0"}, {"a": 10})), ["changed"])

    def test_bool_strings_are_exact_lowercase(self):
        field = {"request": "a", "response": "a", "coerce": ["bool_strings"]}
        self.assertEqual(one(field, {"a": True}, {"a": "true"}), [])
        self.assertEqual(codes(one(field, {"a": True}, {"a": "false"})), ["changed"])
        self.assertEqual(codes(one(field, {"a": True}, {"a": "True"})), ["changed"])
        self.assertEqual(one(dict(field, normalize=["casefold"]), {"a": True}, {"a": "True"}),
                         [])

    def test_coerce_reaches_one_of_and_list_contains(self):
        one_of = {"response": "a", "expected": [1, 2], "check": "one_of",
                  "coerce": ["numeric_strings"]}
        self.assertEqual(one(one_of, response={"a": "2.0"}), [])
        contains = {"request": "want", "response": "got", "check": "contains",
                    "coerce": ["numeric_strings"]}
        self.assertEqual(one(contains, {"want": 1}, {"got": ["1.0"]}), [])


class CheckValidationTests(unittest.TestCase):
    def test_bad_check_rules_raise_with_the_field_named(self):
        bad = [
            {"name": "x", "response": "a", "expected": 1, "tolerance": 1},
            {"name": "x", "response": "a", "expected": 1, "check": "number_equals",
             "tolerance": -1},
            {"name": "x", "response": "a", "expected": 1, "check": "number_equals",
             "tolerance": "wide"},
            {"name": "x", "request": "a", "response": "a", "check": "type_is"},
            {"name": "x", "response": "a", "expected": "date", "check": "type_is"},
            {"name": "x", "response": "a", "expected": ["string"], "check": "type_is"},
            {"name": "x", "response": "a", "check": "type_is"},
            {"name": "x", "request": "a", "response": "a", "check": "matches"},
            {"name": "x", "response": "a", "expected": "a" * 501, "check": "matches"},
            {"name": "x", "response": "a", "expected": "([", "check": "matches"},
            {"name": "x", "response": "a", "expected": 3, "check": "matches"},
            {"name": "x", "response": "a", "expected": 1, "check": "present"},
            {"name": "x", "response": "a", "check": "absent", "normalize": ["strip"]},
            {"name": "x", "response": "a", "check": "present", "coerce": ["bool_strings"]},
            {"name": "x", "response": "a", "expected": "ready", "check": "one_of"},
            {"name": "x", "response": "a", "expected": 1, "check": "unordered_equals"},
            {"name": "x", "response": "a", "expected": 1, "coerce": ["anything"]},
            {"name": "x", "response": "a", "expected": 1, "normalize": ["strip", "strip"]},
            {"name": "x", "response": "a", "expected": 1, "normalize": "strip"},
        ]
        for field in bad:
            with self.subTest(field=field), self.assertRaises(RuleError) as caught:
                validate_rules({"fields": [field]})
            self.assertIn("field 1 ('x')", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
