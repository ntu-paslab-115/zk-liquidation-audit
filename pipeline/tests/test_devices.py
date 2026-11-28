#!/usr/bin/env python3
"""Check Slurm device-file mapping without widening an explicit GPU subset."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cuda_devices import resolve_devices


def run_case(mask, mapping_enabled, expected_mask, inventory='<nvidia_smi_log><gpu><minor_number>7</minor_number><uuid>GPU-b</uuid></gpu><gpu><minor_number>3</minor_number><uuid>GPU-a</uuid></gpu></nvidia_smi_log>'):
    calls = []
    def child(command, **kwargs):
        calls.append(command)
        if command[0] == 'nvidia-smi':
            return subprocess.CompletedProcess(command, 0, inventory, '')
        assert kwargs['env']['CUDA_VISIBLE_DEVICES'] == expected_mask
        assert kwargs['env']['CUDA_DEVICE_ORDER'] == 'PCI_BUS_ID'
        return subprocess.CompletedProcess(command, 0, json.dumps([{'uuid': 'GPU-a'}]), '')
    with patch.dict(os.environ, {'SLURM_STEP_GPUS': '3,7', 'CUDA_VISIBLE_DEVICES': mask,
                                'ZKLA_SLURM_DEVICE_FILES': mapping_enabled}, clear=True):
        with patch('cuda_devices.subprocess.run', side_effect=child):
            assert resolve_devices([0]) == [{'uuid': 'GPU-a'}]
        assert os.environ['CUDA_VISIBLE_DEVICES'] == mask
    return calls


assert len(run_case('0,1', '1', 'GPU-a,GPU-b')) == 2
assert len(run_case('0', '1', '0')) == 1
assert len(run_case('GPU-a,GPU-b', '1', 'GPU-a,GPU-b')) == 1
assert len(run_case('0,1', '0', '0,1')) == 1
try:
    run_case('0,1', '1', 'unused', inventory='<nvidia_smi_log><gpu><minor_number>3</minor_number><uuid>GPU-a</uuid></gpu></nvidia_smi_log>')
except RuntimeError as error:
    assert 'every Slurm-allocated' in str(error)
else:
    raise AssertionError('missing allocated device accepted')
print('PASS: Slurm minors map to UUIDs; explicit subsets and UUID masks preserved; missing devices rejected')
