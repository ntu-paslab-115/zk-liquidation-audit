"""GPU wait transition checks without touching a GPU or starting workers."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'compare_pipeline', Path(__file__).resolve().parents[1]/'scripts/compare_pipeline.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class GPUWaitTests(unittest.TestCase):
    devices = [dict(ordinal=0, uuid='GPU-first'), dict(ordinal=1, uuid='GPU-second')]
    busy = ('GPU-first, 4068285, VLLM::EngineCore, 21150 MiB\n'
            'GPU-second, 4068519, VLLM::EngineCore, 21150 MiB\n')

    def test_waits_until_both_gpus_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            # First GPU frees up first: the remaining job must still block.
            with patch.object(module.subprocess, 'check_output', side_effect=[
                    self.busy, 'GPU-second, 4068519, VLLM::EngineCore, 21150 MiB\n', '']), \
                 patch.object(module.time, 'sleep') as sleep:
                module.check_idle(self.devices, out, wait=True)
            self.assertEqual(sleep.call_count, 2)
            self.assertEqual(json.loads((out/'gpu-wait.json').read_text())['state'], 'ready')

    def test_busy_jobs_still_reject_without_wait_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            with patch.object(module.subprocess, 'check_output', return_value=self.busy), \
                 patch.object(module.time, 'sleep'):
                with self.assertRaisesRegex(RuntimeError, 'PID 4068285'):
                    module.check_idle(self.devices, out)
            report = json.loads((out/'gpu-busy.json').read_text())
            self.assertFalse(report['idle'])
            self.assertEqual(len(report['processes']), 2)

    def test_query_failure_never_launches(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            with patch.object(module.subprocess, 'check_output', side_effect=RuntimeError('NVML unavailable')):
                with self.assertRaisesRegex(RuntimeError, 'NVML unavailable'):
                    module.check_idle(self.devices, out, wait=True)
            self.assertFalse((out/'gpu-idle-preflight.json').exists())


if __name__ == '__main__':
    unittest.main()
