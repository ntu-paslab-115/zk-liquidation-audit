#!/usr/bin/env python3
"""Resolve CUDA-visible ordinals in a child process, preserving the allocation mask."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid


def resolve_devices(ordinals):
    env = os.environ.copy()
    env.setdefault('CUDA_DEVICE_ORDER', 'PCI_BUS_ID')
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), *map(str, ordinals)],
                            env=env, capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise RuntimeError('CUDA allocation preflight failed: '+result.stderr.strip())
    return json.loads(result.stdout)


def probe(ordinals):
    cuda = ctypes.CDLL('libcuda.so.1')
    def check(status, operation):
        if status:
            detail = ctypes.c_char_p()
            cuda.cuGetErrorString(status, ctypes.byref(detail))
            raise RuntimeError(f'{operation}: CUDA error {status}: {detail.value!r}')
    check(cuda.cuInit(0), 'cuInit')
    count = ctypes.c_int()
    check(cuda.cuDeviceGetCount(ctypes.byref(count)), 'cuDeviceGetCount')
    devices = []
    for ordinal in ordinals:
        if not 0 <= ordinal < count.value:
            raise ValueError(f'ordinal {ordinal} is outside {count.value} CUDA-visible devices')
        dev = ctypes.c_int()
        check(cuda.cuDeviceGet(ctypes.byref(dev), ordinal), 'cuDeviceGet')
        raw = (ctypes.c_ubyte*16)()
        check(cuda.cuDeviceGetUuid(ctypes.byref(raw), dev), 'cuDeviceGetUuid')
        name = ctypes.create_string_buffer(256)
        check(cuda.cuDeviceGetName(name, 256, dev), 'cuDeviceGetName')
        # Fail before loading large proving keys if a selected device cannot initialize.
        context = ctypes.c_void_p()
        check(cuda.cuDevicePrimaryCtxRetain(ctypes.byref(context), dev), 'cuDevicePrimaryCtxRetain')
        check(cuda.cuDevicePrimaryCtxRelease(dev), 'cuDevicePrimaryCtxRelease')
        devices.append({'ordinal': ordinal, 'uuid': 'GPU-'+str(uuid.UUID(bytes=bytes(raw))),
                        'name': name.value.decode()})
    return devices


if __name__ == '__main__':
    print(json.dumps(probe([int(x) for x in sys.argv[1:]])))
