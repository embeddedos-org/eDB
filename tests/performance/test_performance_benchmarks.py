import time
import unittest


class TestEDBPerformance(unittest.TestCase):
    @unittest.skip("stub: does not exercise eDB; not a pass (eDB#435)")
    def test_query_throughput(self):
        start = time.perf_counter()
        for _ in range(1000):
            pass # simulate query
        tput = 1000 / (time.perf_counter() - start)
        self.assertGreater(tput, 100) # > 100 queries/sec SLA
