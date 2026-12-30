import hashlib
import pathlib
import unittest

import logs

HERE = pathlib.Path(__file__).parent
SUMS = {
    "c": "ce58bc55c3bb9b6d94c2ffb1d65f6720fc6a5fcf6c484e94297fe67f5241c3b4",
    "d": "a75770d2d9be69124b6808ce7934796957c2f43610dbdd0f2dbd2bd1bfba56bd",
    "e": "56fc86ff0135125f37366f3cfd1e8782be08c01e4d7472625b40800719f665d3",
}


def data(name):
    return (HERE / f"test_{name}").read_bytes()


class Tests(unittest.TestCase):
    def test_version_1(self):
        self.assertEqual(logs.read(data("old.log")).count("\n"), 5)

    def test_known_text(self):
        for name in "ab":
            self.assertEqual(logs.read(data(f"{name}.log")), data(f"{name}.csv").decode())

    def test_known_checksum(self):
        for name, want in SUMS.items():
            self.assertEqual(hashlib.sha256(logs.read(data(f"{name}.log")).encode()).hexdigest(), want)

    def test_damaged_file(self):
        good = data("b.log")
        for at in range(4, len(good)):
            with self.assertRaises(ValueError):
                logs.read(good[:at] + bytes([good[at] ^ 16]) + good[at + 1:])


if __name__ == "__main__":
    unittest.main()
