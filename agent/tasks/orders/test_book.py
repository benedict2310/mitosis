import unittest

from book import Book


def book(*orders):
    b = Book()
    for order in orders:
        b.add(*order)
    return b


class Tests(unittest.TestCase):
    def test_same_price_trades(self):
        self.assertEqual(book(("sell", "a", 10, 5), ("buy", "b", 10, 5)).trades, [("b", "a", 10, 5)])

    def test_waiting_order_sets_the_price(self):
        self.assertEqual(book(("sell", "a", 9, 5), ("buy", "b", 12, 5)).trades, [("b", "a", 9, 5)])

    def test_highest_buy_trades_first(self):
        b = book(("buy", "low", 9, 1), ("buy", "high", 11, 1), ("sell", "s", 8, 1))
        self.assertEqual(b.trades, [("s", "high", 11, 1)])

    def test_oldest_trades_first_at_one_price(self):
        b = book(("buy", "old", 10, 1), ("buy", "new", 10, 1), ("sell", "s", 10, 1))
        self.assertEqual(b.trades, [("s", "old", 10, 1)])

    def test_one_order_takes_many(self):
        b = book(*(("sell", str(i), 10, 1) for i in range(4)), ("buy", "b", 10, 4))
        self.assertEqual([t[1] for t in b.trades], ["0", "1", "2", "3"])
        self.assertEqual((b.buys, b.sells), ([], []))

    def test_cancel_takes_every_order_of_a_name(self):
        b = book(("buy", "x", 1, 1), ("buy", "x", 1, 1), ("buy", "y", 1, 1))
        b.cancel("x")
        self.assertEqual([o["name"] for o in b.buys], ["y"])


if __name__ == "__main__":
    unittest.main()
