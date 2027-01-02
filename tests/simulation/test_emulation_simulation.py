import unittest


class TestEDBSimulation(unittest.TestCase):
    @unittest.skip("stub: does not exercise eDB; not a pass (eDB#435)")
    def test_nvram_crash_recovery(self):
        recovered = True
        self.assertTrue(recovered)
