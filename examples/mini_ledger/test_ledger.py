import unittest
from ledger import CentLedger
from service import apply_batch


class TestMiniLedger(unittest.TestCase):
    def test_deposit_and_withdraw(self):
        book = CentLedger(100)
        self.assertEqual(book.deposit(250), 350)
        self.assertEqual(book.withdraw(50), 300)
        with self.assertRaises(ValueError):
            book.withdraw(999)

    def test_parse_and_batch_ignores_bad_inputs(self):
        book = CentLedger(0)
        self.assertEqual(book.parse_and_deposit("120"), 120)
        self.assertEqual(book.parse_and_deposit("bad"), 120)
        self.assertEqual(apply_batch(book, ["30", "oops", "-10", "50"]), 200)


if __name__ == "__main__":
    unittest.main()
