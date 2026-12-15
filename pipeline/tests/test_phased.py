"""CPU-only regression tests for the phased ablation scheduler."""
import csv
import io
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import Runtime, parser


class TestPhased(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name) / 'batch'
        rt = self.rt = Runtime.__new__(Runtime)
        rt.args = parser().parse_args(['accounts.json', '--out', str(self.out), '--epochs', '4',
                                       '--queue-depth', '4', '--mode', 'phased'])
        rt.prep = Mock()
        rt.prep.call.return_value = {'unhealthy': 0}
        rt.provers = [Mock(), Mock()]
        rt.prep_mode = 'serial'
        rt.selected = ['GPU-0']
        rt.prover_devices = rt.selected * 2
        rt.sources = [Path('accounts.json')]
        rt.n = 1024
        rt.load_workers_ms = rt.setup_ms = 0

    def test_no_prep_during_proving(self):
        ready = threading.Barrier(2, timeout=3)

        def prove(_):
            self.assertEqual(self.rt.prep.call.call_count, 4)
            ready.wait()  # Requires two workers even though stage overlap is off.
            return {'verified': True}

        for w in self.rt.provers:
            w.call.side_effect = prove
        with redirect_stdout(io.StringIO()):
            result = self.rt.batch(self.out)
        self.assertEqual(result['verified_proofs'], 4)
        with (self.out / 'epochs.csv').open() as f:
            rows = list(csv.DictReader(f))
        self.assertLessEqual(max(float(r['prepared_ms']) for r in rows),
                             min(float(r['prove_start_ms']) for r in rows))

    def test_queue_limit(self):
        with self.assertRaisesRegex(ValueError, 'queue depth'):
            self.rt.batch(self.out, epochs=5)
        self.rt.prep.call.assert_not_called()

    def test_unhealthy_batch_never_proved(self):
        self.rt.prep.call.side_effect = [{'unhealthy': 0}] * 3 + [{'unhealthy': 1}]
        with self.assertRaisesRegex(RuntimeError, 'unhealthy'):
            self.rt.batch(self.out)
        for worker in self.rt.provers:
            worker.call.assert_not_called()
        self.assertFalse((self.out / 'summary.json').exists())


if __name__ == '__main__':
    unittest.main()
