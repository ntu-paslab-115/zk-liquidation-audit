"""Check that within-process streams and touching intervals cannot inflate overlap."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from trace_ablation import concurrency


class TestConcurrency(unittest.TestCase):
    def test_overlapping_same_process(self):
        self.assertEqual(concurrency([(0, 10, 1), (1, 7, 1), (7, 12, 1)]), {1: 12})

    def test_switch_and_gap(self):
        self.assertEqual(concurrency([(1, 3, 1), (3, 5, 2), (9, 10, 1)]), {1: 5})

    def test_simultaneous_pids(self):
        self.assertEqual(concurrency([(0, 10, 1), (1, 8, 1), (3, 9, 2), (5, 7, 3)]),
                         {1: 4, 2: 4, 3: 2})


if __name__ == '__main__':
    unittest.main()
