"""Amostragem local. GPU é do dispositivo inteiro, não atribuída ao aplicativo."""

import ctypes as C
import os
from pathlib import Path
import time
import psutil


class Sampler:
    def __init__(self, pid, include_children=True):
        self.include_children = include_children
        self.pid = pid
        self.last = {}
        self.cpu = 0.0
        self.rss = 0.0
        self.t0 = time.perf_counter()
        self.gpu = None
        self.gpu_peak = 0
        self.gpu_base = None
        self.gpu_util = 0
        if os.name == 'nt':
            candidates = [
                Path(os.environ['WINDIR']) / 'System32/nvml.dll',
                Path('C:/Program Files/NVIDIA Corporation/NVSMI/nvml.dll'),
            ]
            for p in candidates:
                if not p.is_file():
                    continue
                try:
                    n = C.WinDLL(str(p))
                    n.nvmlInit_v2.restype = C.c_int
                    if n.nvmlInit_v2() != 0:
                        continue
                    device = C.c_void_p()
                    n.nvmlDeviceGetHandleByIndex_v2.argtypes = [C.c_uint, C.POINTER(C.c_void_p)]
                    if n.nvmlDeviceGetHandleByIndex_v2(0, C.byref(device)) != 0:
                        continue
                    self.gpu = (n, device)
                    break
                except (OSError, AttributeError):
                    pass
        self.sample()

    def sample(self):
        try:
            parent = psutil.Process(self.pid)
            members = [parent]
            if self.include_children:
                members.extend(parent.children(recursive=True))
            rss = 0
            for p in members:
                try:
                    t = p.cpu_times()
                    value = t.user + t.system
                    rss += p.memory_info().rss
                    key = (p.pid, p.create_time())
                    previous = self.last.get(key, value)
                    self.cpu += max(0, value - previous)
                    self.last[key] = value
                except psutil.Error:
                    continue
            self.rss = max(self.rss, rss / 1024**2)
        except psutil.Error:
            pass
        if self.gpu:

            class Memory(C.Structure):
                _fields_ = [('total', C.c_ulonglong), ('free', C.c_ulonglong), ('used', C.c_ulonglong)]

            class Util(C.Structure):
                _fields_ = [('gpu', C.c_uint), ('memory', C.c_uint)]

            n, d = self.gpu
            m = Memory()
            u = Util()
            if n.nvmlDeviceGetMemoryInfo(d, C.byref(m)) == 0:
                mb = m.used / 1024**2
                if self.gpu_base is None:
                    self.gpu_base = mb
                self.gpu_peak = max(self.gpu_peak, mb)
            if n.nvmlDeviceGetUtilizationRates(d, C.byref(u)) == 0:
                self.gpu_util = max(self.gpu_util, u.gpu)

    def result(self):
        self.sample()
        elapsed = time.perf_counter() - self.t0
        out = {
            'rss_peak_mb': self.rss,
            'sampled_cpu_seconds': round(self.cpu, 4),
            'sampled_cpu_percent_one_core': round(100 * self.cpu / max(elapsed, 0.001), 2),
        }
        if self.gpu_base is not None:
            out.update(
                gpu_device_baseline_mb=self.gpu_base,
                gpu_device_peak_mb=self.gpu_peak,
                gpu_device_peak_delta_mb=self.gpu_peak - self.gpu_base,
                gpu_device_peak_utilization=self.gpu_util,
            )
        return out
