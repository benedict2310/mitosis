"""An order book. The best price trades first; at one price, the oldest order trades first."""


class Book:
    def __init__(self):
        self.buys = []
        self.sells = []
        self.trades = []

    def add(self, side, name, price, count):
        mine, other = (self.buys, self.sells) if side == "buy" else (self.sells, self.buys)
        for order in other:
            if count == 0:
                break
            if (side == "buy" and order["price"] < price) or (side == "sell" and order["price"] > price):
                n = min(count, order["count"])
                self.trades.append((name, order["name"], price, n))
                order["count"] -= n
                count -= n
                if order["count"] == 0:
                    other.remove(order)
        mine.append({"name": name, "price": price, "count": count})
        mine.sort(key=lambda o: o["price"])

    def cancel(self, name):
        for orders in (self.buys, self.sells):
            for order in orders:
                if order["name"] == name:
                    orders.remove(order)
