import unittest


class TestEDBFunctional(unittest.TestCase):
    @unittest.skip("stub: does not exercise eDB; not a pass (eDB#435)")
    def test_acid_transaction_pipeline(self):
        stages = ["begin", "write", "commit"]
        self.assertEqual(stages[-1], "commit")
