import unittest
import target


class TestParseNumber(unittest.TestCase):
    def test_valid_int(self):
        self.assertEqual(target.parse_number("42"), 42)

    def test_invalid_returns_none(self):
        self.assertIsNone(target.parse_number("abc"))


if __name__ == "__main__":
    unittest.main()
