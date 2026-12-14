import unittest

from field_echo import RuleError, check_contract, get_path, make_rules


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


if __name__ == "__main__":
    unittest.main()
