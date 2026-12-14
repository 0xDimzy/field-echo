import copy
import random
import unittest
from decimal import Decimal

from field_echo import (
    ContractError,
    RuleError,
    __version__,
    assert_contract,
    check_contract,
    get_path,
    make_rules,
    validate_rules,
)


class CoreTests(unittest.TestCase):
    def test_paths_and_indexes(self):
        document = {"items": [{"id": 7}]}
        self.assertEqual(get_path(document, "$.items[0].id"), 7)
        self.assertEqual(get_path(document, "$"), document)

    def test_dropped_and_changed_are_distinct(self):
        rules = {"fields": [
            {"name": "approver", "request": "approver", "response": "plan.approver"},
            {"name": "limit", "request": "limit", "response": "plan.limit"},
        ]}
        findings = check_contract(
            {"approver": "u1", "limit": 10}, {"plan": {"limit": 100}}, rules
        )
        self.assertEqual([item.code for item in findings], ["dropped", "changed"])

    def test_number_equals_accepts_json_number_forms(self):
        rules = {"fields": [{
            "request": "amount", "response": "amount", "check": "number_equals"
        }]}
        self.assertEqual(check_contract({"amount": "250.00"}, {"amount": 250}, rules), [])

    def test_equals_keeps_bool_and_string_distinct(self):
        self.assertEqual(check_contract({"a": True}, {"a": 1})[0].code, "changed")
        self.assertEqual(check_contract({"a": "1"}, {"a": 1})[0].code, "changed")

    def test_optional_request_field_is_skipped(self):
        rules = {"fields": [{
            "request": "note", "response": "note", "required": False
        }]}
        self.assertEqual(check_contract({}, {}, rules), [])

    def test_required_request_field_is_reported(self):
        rules = {"fields": [{"request": "note", "response": "note"}]}
        self.assertEqual(check_contract({}, {}, rules)[0].code, "request_missing")

    def test_present_absent_and_contains(self):
        rules = {"fields": [
            {"response": "id", "check": "present"},
            {"response": "debug", "check": "absent"},
            {"request": "role", "response": "roles", "check": "contains"},
        ]}
        self.assertEqual(
            check_contract({"role": "admin"}, {"id": 1, "roles": ["admin"]}, rules), []
        )
        bad = check_contract({"role": "admin"}, {"debug": True, "roles": []}, rules)
        self.assertEqual([item.code for item in bad], ["dropped", "unexpected", "changed"])

    def test_normalizers_are_explicit(self):
        rules = {"fields": [{
            "request": "currency", "response": "currency",
            "normalize": ["strip", "casefold"],
        }]}
        self.assertEqual(check_contract({"currency": " USD "}, {"currency": "usd"}, rules), [])

    def test_auto_rules_and_ignore(self):
        rules = make_rules({"a": {"b": 1}, "trace": {"id": "x"}}, ignore=["trace"])
        self.assertEqual([f["request"] for f in rules["fields"]], ["a.b"])

    def test_literal_expected_value(self):
        rules = {"fields": [{"response": "status", "expected": "ready"}]}
        self.assertEqual(check_contract({}, {"status": "ready"}, rules), [])

    def test_bad_rules_raise(self):
        with self.assertRaises(RuleError):
            check_contract({}, {}, {"fields": [{"response": "a..b", "expected": 1}]})
        with self.assertRaises(RuleError):
            check_contract({}, {}, {"fields": [{"response": "a", "check": "magic"}]})


class RulesDocumentTests(unittest.TestCase):
    def test_version_and_a_full_document(self):
        self.assertEqual(__version__, "0.2.0")
        validate_rules({
            "version": 1, "name": "plan", "description": "synthetic example",
            "$schema": "https://example.invalid/rules.json",
            "fields": [{"name": "a", "response": "a", "expected": 1,
                        "severity": "warning", "redact": True}],
        })

    def test_bad_documents_raise(self):
        field = {"response": "a", "expected": 1}
        bad = [
            [], {"fields": "a"}, {"fields": []}, {"fields": [field], "extra": 1},
            {"version": 2, "fields": [field]}, {"version": True, "fields": [field]},
            {"version": "1", "fields": [field]}, {"name": 3, "fields": [field]},
            {"fields": ["a"]}, {"fields": [{"expected": 1}]},
            {"fields": [dict(field, surprise=1)]},
            {"fields": [{"request": "a", "response": "a", "expected": 1}]},
            {"fields": [{"response": "a"}]},
            {"fields": [dict(field, name="  ")]},
            {"fields": [dict(field, required=1)]},
            {"fields": [dict(field, redact="yes")]},
            {"fields": [dict(field, severity="fatal")]},
            {"fields": [dict(field, response=None)]},
        ]
        for rules in bad:
            with self.subTest(rules=rules), self.assertRaises(RuleError):
                validate_rules(rules)


class AssertContractTests(unittest.TestCase):
    rules = {"fields": [
        {"name": "limit", "request": "limit", "response": "limit"},
        {"name": "note", "request": "note", "response": "note", "severity": "warning"},
    ]}

    def test_pass_returns_findings_below_the_threshold(self):
        findings = assert_contract({"limit": 1, "note": "a"}, {"limit": 1}, self.rules)
        self.assertEqual([f.code for f in findings], ["dropped"])
        with self.assertRaises(ContractError):
            assert_contract({"limit": 1, "note": "a"}, {"limit": 1}, self.rules,
                            fail_on="warning")

    def test_error_carries_only_the_failing_findings(self):
        with self.assertRaises(ContractError) as caught:
            assert_contract({"limit": 1, "note": "a"}, {}, self.rules)
        self.assertIsInstance(caught.exception, AssertionError)
        self.assertEqual([f.field for f in caught.exception.findings], ["limit"])

    def test_never_and_a_bad_threshold(self):
        self.assertEqual(len(assert_contract({"limit": 1, "note": "a"}, {}, self.rules,
                                             fail_on="never")), 2)
        with self.assertRaises(ValueError):
            assert_contract({}, {}, self.rules, fail_on="fatal")

    def test_message_names_fields_never_values(self):
        rules = {"fields": [{"name": "token", "response": "token",
                             "expected": "do-not-print-expected", "redact": True}]}
        with self.assertRaises(ContractError) as caught:
            assert_contract({}, {"token": "do-not-print-actual"}, rules)
        self.assertIn("token", str(caught.exception))
        self.assertNotIn("do-not-print", str(caught.exception))

    def test_redact_flag_reaches_the_finding_not_the_dict(self):
        rules = {"fields": [{"response": "a", "expected": 1, "redact": True}]}
        finding = check_contract({}, {"a": 2}, rules)[0]
        self.assertTrue(finding.redact)
        self.assertNotIn("redact", finding.to_dict())
        self.assertEqual(finding.to_dict()["actual"], 2)


class MakeRulesTests(unittest.TestCase):
    def test_version_empty_leaves_and_a_list_root(self):
        rules = make_rules({"a": {}, "b": [], "c": None})
        self.assertEqual(rules["version"], 1)
        self.assertEqual([f["request"] for f in rules["fields"]], ["a", "b", "c"])
        self.assertEqual([f["request"] for f in make_rules([1, {"a": 2}])["fields"]],
                         ["[0]", "[1].a"])

    def test_unsafe_keys_become_pointers_that_check(self):
        request = {"a.b": 1, "": 2, "*": 3, "$ref": 4, "ok": {"x[0]": 5}, "plain": 6}
        paths = [f["request"] for f in make_rules(request)["fields"]]
        self.assertEqual(paths, ["/a.b", "/", "/*", "/$ref", "/ok/x[0]", "plain"])
        self.assertEqual(check_contract(request, copy.deepcopy(request)), [])
        response = copy.deepcopy(request)
        response["a.b"] = 9
        findings = check_contract(request, response)
        self.assertEqual([(f.code, f.response_path) for f in findings],
                         [("changed", "/a.b")])

    def test_ignore_by_prefix_pointer_and_wildcard(self):
        request = {"trace": {"id": 1}, "a.b": {"c": 2},
                   "items": [{"id": 1}, {"id": 2}], "keep": 3}
        rules = make_rules(request, ignore=["/trace", "/a.b", "items[*].id"])
        self.assertEqual([f["request"] for f in rules["fields"]], ["keep"])


def _deep(levels):
    document = {"leaf": 1}
    for _ in range(levels):
        document = {"a": document}
    return document


class DepthTests(unittest.TestCase):
    def test_very_deep_documents_fail_clearly(self):
        with self.assertRaises(ValueError):
            make_rules(_deep(250))
        rules = {"fields": [{"request": "$", "response": "$"}]}
        with self.assertRaises(ValueError):
            check_contract(_deep(250), _deep(250), rules)
        self.assertEqual(check_contract(_deep(50), _deep(50)), [])

    def test_a_cycle_is_a_depth_error_not_a_hang(self):
        document = {}
        document["self"] = document
        with self.assertRaises(ValueError):
            make_rules(document)


def _random_value(rng, depth):
    if depth <= 0 or rng.random() < 0.35:
        return rng.choice([None, True, False, 0, 1, 7, -3, "usd", "", 2.5,
                           Decimal("1.50")])
    if rng.random() < 0.5:
        return [_random_value(rng, depth - 1) for _ in range(rng.randrange(4))]
    keys = rng.sample(["a", "b", "code", "items", "max", "note"], rng.randrange(1, 4))
    return {key: _random_value(rng, depth - 1) for key in keys}


def _leaf_segments(document, prefix=()):
    if isinstance(document, dict) and document:
        return [leaf for key in document
                for leaf in _leaf_segments(document[key], prefix + (key,))]
    if isinstance(document, list) and document:
        return [leaf for index, item in enumerate(document)
                for leaf in _leaf_segments(item, prefix + (index,))]
    return [prefix]


class PropertyTests(unittest.TestCase):
    """Seeded, so a failure here reproduces exactly."""

    def documents(self):
        rng = random.Random(20261214)
        return rng, [{"id": rng.randrange(1000), "body": _random_value(rng, 3)}
                     for _ in range(50)]

    def test_a_document_always_matches_itself(self):
        _, documents = self.documents()
        for document in documents:
            self.assertEqual(check_contract(document, copy.deepcopy(document)), [])

    def test_removing_a_ruled_leaf_always_drops_it(self):
        rng, documents = self.documents()
        for document in documents:
            # Dict leaves only: removing a list element renumbers its neighbours.
            leaves = [s for s in _leaf_segments(document) if isinstance(s[-1], str)]
            segments = rng.choice(leaves)
            response = copy.deepcopy(document)
            parent = response
            for segment in segments[:-1]:
                parent = parent[segment]
            del parent[segments[-1]]
            findings = check_contract(document, response)
            self.assertIn("dropped", [f.code for f in findings],
                          f"removed {segments} from {document!r}")


if __name__ == "__main__":
    unittest.main()
