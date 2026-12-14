import unittest

from field_echo import RuleError, check_contract, get_path, resolve_path, validate_rules
from field_echo.core import MISSING


class DotPathTests(unittest.TestCase):
    def test_dot_indexes_and_root_forms(self):
        document = {"items": [{"id": 7}, {"id": 8}]}
        self.assertEqual(get_path(document, "items[1].id"), 8)
        self.assertEqual(get_path(document, "$.items[0].id"), 7)
        self.assertEqual(get_path(document, "$"), document)
        self.assertEqual(get_path([{"a": 1}], "$[0].a"), 1)
        self.assertEqual(get_path([{"a": 1}], "[0].a"), 1)

    def test_missing_is_not_an_error(self):
        self.assertIs(get_path({"a": [1]}, "a[5]"), MISSING)
        self.assertIs(get_path({"a": 1}, "a.b"), MISSING)
        self.assertEqual(resolve_path({"a": 1}, "b.c"), [])

    def test_a_star_inside_a_key_is_literal(self):
        self.assertEqual(get_path({"a*": 3}, "a*"), 3)

    def test_invalid_paths_raise(self):
        for path in ("", "a..b", "a.", ".a", "a[", "a[]", "a[-1]", "a[1]b", "a.[0]", "$."):
            with self.subTest(path=path), self.assertRaises(RuleError):
                get_path({}, path)
        with self.assertRaises(RuleError):
            get_path({}, 3)

    def test_get_path_refuses_wildcards(self):
        with self.assertRaises(RuleError):
            get_path({"items": [1]}, "items[*]")


class PointerTests(unittest.TestCase):
    def setUp(self):
        self.document = {
            "a/b": {"~key": 1},
            "~1": 2,
            "": 3,
            "0": "dict zero",
            "*": "literal star",
            "items": [10, 20],
        }

    def test_escapes_in_rfc_order(self):
        self.assertEqual(get_path(self.document, "/a~1b/~0key"), 1)
        # "~01" is "~1", not "/": ~1 is unescaped before ~0.
        self.assertEqual(get_path(self.document, "/~01"), 2)

    def test_empty_key_and_literal_star(self):
        self.assertEqual(get_path(self.document, "/"), 3)
        matches = resolve_path(self.document, "/*")
        self.assertEqual([(m.path, m.captures, m.value) for m in matches],
                         [("/*", (), "literal star")])

    def test_numeric_segment_depends_on_the_node(self):
        self.assertEqual(get_path(self.document, "/0"), "dict zero")
        self.assertEqual(get_path(self.document, "/items/1"), 20)
        self.assertIs(get_path(self.document, "/items/9"), MISSING)
        self.assertIs(get_path(self.document, "/items/foo"), MISSING)
        # Only a list rejects "01" and "-"; in a dict they are plain keys.
        self.assertEqual(get_path({"a": {"01": 1, "-": 2}}, "/a/01"), 1)
        self.assertEqual(get_path({"a": {"01": 1, "-": 2}}, "/a/-"), 2)

    def test_bad_escapes_and_indexes_raise(self):
        for path in ("/a~2b", "/a~", "/items/01", "/items/-"):
            with self.subTest(path=path), self.assertRaises(RuleError):
                get_path(self.document, path)


class WildcardTests(unittest.TestCase):
    def test_list_wildcard_in_index_order(self):
        matches = resolve_path({"items": [{"id": 1}, {"id": 2}]}, "items[*].id")
        self.assertEqual([m.path for m in matches], ["items[0].id", "items[1].id"])
        self.assertEqual([m.captures for m in matches], [(0,), (1,)])
        self.assertEqual([m.value for m in matches], [1, 2])

    def test_dict_wildcard_in_sorted_key_order(self):
        document = {"limits": {"usd": {"max": 5}, "eur": {"max": 3}}}
        matches = resolve_path(document, "limits.*.max")
        self.assertEqual([m.path for m in matches], ["limits.eur.max", "limits.usd.max"])
        self.assertEqual([m.captures for m in matches], [("eur",), ("usd",)])

    def test_both_spellings_match_both_kinds(self):
        self.assertEqual([m.value for m in resolve_path([1, 2], "*")], [1, 2])
        self.assertEqual([m.path for m in resolve_path({"a": 1}, "[*]")], ["a"])

    def test_unsafe_keys_render_as_a_pointer_that_reads_back(self):
        document = {"a": {"b.c": 1, "": 2, "*": 3}}
        matches = resolve_path(document, "a.*")
        self.assertEqual([m.path for m in matches], ["/a/", "/a/*", "/a/b.c"])
        for match in matches:
            self.assertEqual(get_path(document, match.path), match.value)

    def test_concrete_path_is_reported_as_written(self):
        self.assertEqual(resolve_path({"a": 1}, "$.a")[0].path, "$.a")


def rules(*fields):
    return {"fields": list(fields)}


class WildcardRuleTests(unittest.TestCase):
    def test_list_pairs_and_a_dropped_partner(self):
        ruled = rules({"name": "id", "request": "items[*].id",
                       "response": "plan.items[*].id"})
        request = {"items": [{"id": 1}, {"id": 2}, {"id": 3}]}
        response = {"plan": {"items": [{"id": 1}, {"note": "x"}, {"id": 30}]}}
        findings = check_contract(request, response, ruled)
        self.assertEqual([(f.code, f.request_path, f.response_path) for f in findings], [
            ("dropped", "items[1].id", "plan.items[1].id"),
            ("changed", "items[2].id", "plan.items[2].id"),
        ])
        self.assertEqual(findings[0].expected, 2)

    def test_dict_pairs_by_key_and_extra_response_keys_are_ignored(self):
        ruled = rules({"request": "limits.*.max", "response": "limits.*.max"})
        request = {"limits": {"usd": {"max": 5}, "eur": {"max": 3}}}
        response = {"limits": {"usd": {"max": 5}, "gbp": {"max": 9}}}
        findings = check_contract(request, response, ruled)
        self.assertEqual([(f.code, f.response_path) for f in findings],
                         [("dropped", "limits.eur.max")])

    def test_two_wildcards_pair_on_both_captures(self):
        ruled = rules({"request": "rows[*].cells[*]", "response": "rows[*].cells[*]"})
        request = {"rows": [{"cells": [1, 2]}, {"cells": [3]}]}
        response = {"rows": [{"cells": [1, 2]}, {"cells": [3, 4]}]}
        self.assertEqual(check_contract(request, response, ruled), [])
        response["rows"][0]["cells"][1] = 20
        findings = check_contract(request, response, ruled)
        self.assertEqual([f.response_path for f in findings], ["rows[0].cells[1]"])

    def test_dropped_unsafe_key_names_a_pointer(self):
        ruled = rules({"request": "a.*", "response": "b.*"})
        findings = check_contract({"a": {"x.y": 1}}, {"b": {}}, ruled)
        self.assertEqual([(f.code, f.response_path) for f in findings],
                         [("dropped", "/b/x.y")])

    def test_wildcard_counts_must_match(self):
        with self.assertRaises(RuleError):
            validate_rules(rules({"request": "a[*].b[*]", "response": "a[*].b"}))
        with self.assertRaises(RuleError):
            validate_rules(rules({"request": "a[*]", "response": "a"}))

    def test_literal_checked_against_every_match(self):
        ruled = rules({"response": "items[*].state", "expected": "ready"})
        response = {"items": [{"state": "ready"}, {"state": "draft"}]}
        findings = check_contract({}, response, ruled)
        self.assertEqual([(f.code, f.response_path) for f in findings],
                         [("changed", "items[1].state")])
        self.assertEqual([f.code for f in check_contract({}, {"items": []}, ruled)],
                         ["dropped"])

    def test_concrete_request_checked_against_every_match(self):
        ruled = rules({"request": "currency", "response": "items[*].currency"})
        response = {"items": [{"currency": "usd"}, {"currency": "eur"}]}
        findings = check_contract({"currency": "usd"}, response, ruled)
        self.assertEqual([(f.code, f.request_path) for f in findings],
                         [("changed", "currency")])

    def test_present_pairs_and_present_alone(self):
        paired = rules({"request": "items[*].id", "response": "items[*].id",
                        "check": "present"})
        findings = check_contract({"items": [{"id": 1}, {"id": 2}]},
                                  {"items": [{"id": 9}]}, paired)
        self.assertEqual([(f.code, f.response_path) for f in findings],
                         [("dropped", "items[1].id")])
        alone = rules({"response": "items[*].id", "check": "present"})
        self.assertEqual(check_contract({}, {"items": [{"id": 1}]}, alone), [])
        self.assertEqual([f.code for f in check_contract({}, {"items": []}, alone)],
                         ["dropped"])

    def test_absent_reports_every_match(self):
        ruled = rules({"response": "items[*].debug", "check": "absent"})
        self.assertEqual(check_contract({}, {"items": [{}, {}]}, ruled), [])
        findings = check_contract({}, {"items": [{"debug": 1}, {"debug": 2}]}, ruled)
        self.assertEqual([(f.code, f.response_path) for f in findings], [
            ("unexpected", "items[0].debug"),
            ("unexpected", "items[1].debug"),
        ])

    def test_no_request_matches_required_or_not(self):
        required = rules({"request": "items[*].id", "response": "items[*].id"})
        self.assertEqual([f.code for f in check_contract({"items": []}, {}, required)],
                         ["request_missing"])
        optional = rules({"request": "items[*].id", "response": "items[*].id",
                          "required": False})
        self.assertEqual(check_contract({"items": []}, {}, optional), [])


    def test_present_with_a_missing_request_field(self):
        ruled = rules({"request": "note", "response": "note", "check": "present"})
        self.assertEqual([f.code for f in check_contract({}, {"note": 1}, ruled)],
                         ["request_missing"])
        optional = rules({"request": "note", "response": "note", "check": "present",
                          "required": False})
        self.assertEqual(check_contract({}, {}, optional), [])


if __name__ == "__main__":
    unittest.main()
