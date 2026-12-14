import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from field_echo.jsonio import InputError, dumps_json, parse_json, read_json


class ParseTests(unittest.TestCase):
    def test_fractional_numbers_are_exact_decimals(self):
        document = parse_json('{"a": 0.1, "b": 1.10, "c": 1e2, "d": 7}')
        self.assertEqual(document["a"], Decimal("0.1"))
        self.assertEqual(str(document["b"]), "1.10")
        self.assertIsInstance(document["c"], Decimal)
        self.assertIs(type(document["d"]), int)

    def test_nan_and_infinity_are_rejected(self):
        for text in ('{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}', "NaN"):
            with self.subTest(text=text), self.assertRaises(InputError):
                parse_json(text)

    def test_duplicate_keys_are_rejected_at_any_level(self):
        with self.assertRaises(InputError):
            parse_json('{"a": 1, "a": 2}')
        with self.assertRaises(InputError):
            parse_json('{"a": [{"b": 1, "b": 2}]}')

    def test_errors_name_source_and_position_without_echoing_content(self):
        with self.assertRaises(InputError) as caught:
            parse_json('{\n  "a": synthetic-secret\n}', source="request.json")
        message = str(caught.exception)
        self.assertIn("request.json", message)
        self.assertIn("line 2", message)
        self.assertNotIn("synthetic-secret", message)

    def test_duplicate_key_name_is_not_echoed(self):
        with self.assertRaises(InputError) as caught:
            parse_json('{"syntheticsecretkey": 1, "syntheticsecretkey": 2}')
        self.assertNotIn("syntheticsecretkey", str(caught.exception))

    def test_depth_limit(self):
        self.assertEqual(parse_json("1", max_depth=0), 1)
        self.assertEqual(parse_json('{"a": {}}', max_depth=2), {"a": {}})
        with self.assertRaises(InputError):
            parse_json('{"a": {}}', max_depth=1)
        with self.assertRaises(InputError):
            parse_json("[" * 101 + "]" * 101)

    def test_absurd_nesting_is_an_input_error_not_a_crash(self):
        with self.assertRaises(InputError):
            parse_json("[" * 5000 + "]" * 5000)

    def test_empty_and_trailing_content_are_rejected(self):
        for text in ("", "  ", "{} {}", "{'a': 1}"):
            with self.subTest(text=text), self.assertRaises(InputError):
                parse_json(text)


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_a_file(self):
        path = self.root / "a.json"
        path.write_text('{"a": 1.10}', encoding="utf-8")
        self.assertEqual(str(read_json(str(path))["a"]), "1.10")

    def test_missing_file_and_directory_are_input_errors(self):
        with self.assertRaises(InputError) as caught:
            read_json(str(self.root / "no.json"))
        self.assertIn("no such file", str(caught.exception))
        with self.assertRaises(InputError):
            read_json(str(self.root))

    def test_max_bytes_applies_to_files(self):
        path = self.root / "a.json"
        path.write_text('{"a": "0123456789"}', encoding="utf-8")
        with self.assertRaises(InputError) as caught:
            read_json(str(path), max_bytes=8)
        self.assertIn("limit", str(caught.exception))
        self.assertEqual(read_json(str(path), max_bytes=64)["a"], "0123456789")

    def test_max_bytes_applies_to_stdin(self):
        stream = io.BytesIO(b'{"a": "0123456789"}')
        with self.assertRaises(InputError):
            read_json("-", max_bytes=8, stdin=stream)

    def test_stdin_binary_and_text(self):
        self.assertEqual(read_json("-", stdin=io.BytesIO(b'{"a": 1}')), {"a": 1})
        self.assertEqual(read_json("-", stdin=io.StringIO('{"a": 1}')), {"a": 1})

    def test_invalid_utf8_is_rejected(self):
        path = self.root / "a.json"
        path.write_bytes(b'{"a": "\xff"}')
        with self.assertRaises(InputError) as caught:
            read_json(str(path))
        self.assertIn("UTF-8", str(caught.exception))

    def test_max_bytes_must_be_positive(self):
        with self.assertRaises(ValueError):
            read_json("-", max_bytes=0, stdin=io.BytesIO(b"{}"))


class DumpsTests(unittest.TestCase):
    def test_decimal_digits_survive_exactly(self):
        text = dumps_json(
            {"a": Decimal("1.10"), "b": Decimal("0.123456789012345678901234567890")},
            indent=None,
        )
        self.assertIn("1.10", text)
        self.assertIn("0.123456789012345678901234567890", text)
        self.assertNotIn('"1.10"', text)  # a number, not a string

    def test_decimal_forms_are_valid_json_numbers(self):
        for value in ("1E+2", "1E-7", "-0.0", "0.000", "12345678901234567890.5"):
            with self.subTest(value=value):
                self.assertEqual(parse_json(dumps_json(Decimal(value))), Decimal(value))

    def test_round_trip(self):
        document = {
            "text": "café \"quoted\" \\ \n\t",
            "numbers": [1, Decimal("2.50"), -3, 1.5],
            "flags": [True, False, None],
            "nested": {"empty": {}, "list": []},
        }
        for indent in (2, None, 0, 4):
            with self.subTest(indent=indent):
                # 1.5 comes back as a Decimal, which still compares equal.
                self.assertEqual(parse_json(dumps_json(document, indent=indent)), document)

    def test_bool_is_not_an_int_and_tuple_is_an_array(self):
        self.assertEqual(dumps_json([True, 1, (2, 3)], indent=None), "[true, 1, [2, 3]]")

    def test_indent_shape(self):
        self.assertEqual(dumps_json({"a": [1]}), '{\n  "a": [\n    1\n  ]\n}')
        self.assertEqual(dumps_json({}), "{}")
        self.assertEqual(dumps_json([]), "[]")

    def test_non_finite_numbers_are_rejected(self):
        for value in (Decimal("NaN"), Decimal("Infinity"), float("nan"), float("inf")):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                dumps_json({"a": value})

    def test_non_string_keys_and_other_types_are_rejected(self):
        with self.assertRaises(TypeError):
            dumps_json({1: "a"})
        for value in ({1, 2}, b"bytes", object()):
            with self.subTest(value=type(value).__name__), self.assertRaises(TypeError):
                dumps_json(value)

    def test_cycles_are_rejected_but_shared_values_are_fine(self):
        document = {"a": []}
        document["a"].append(document)
        with self.assertRaises(ValueError):
            dumps_json(document)
        shared = [1]
        self.assertEqual(dumps_json([shared, shared], indent=None), "[[1], [1]]")

    def test_lone_surrogates_stay_writable_and_round_trip(self):
        text = dumps_json({"a": "\ud800"})
        text.encode("utf-8")  # must not raise
        self.assertEqual(parse_json(text), {"a": "\ud800"})


if __name__ == "__main__":
    unittest.main()
