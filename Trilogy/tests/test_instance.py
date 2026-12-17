import unittest

from trilogy import instance


class SingleInstance(unittest.TestCase):
    def test_first_copy_gets_it(self):
        self.assertTrue(instance.acquire())
