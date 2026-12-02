"""Optional per-device PCIe counters from NVIDIA's installed driver."""
import ctypes
import os
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _load():
    if os.name == "nt":
        candidates = [Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvml.dll"]
        program_files = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles")
        if program_files:
            candidates.append(Path(program_files) / "NVIDIA Corporation" / "NVSMI" / "nvml.dll")
    else:
        candidates = ["libnvidia-ml.so.1"]

    for candidate in candidates:
        try:
            library = ctypes.CDLL(str(candidate))
            library.nvmlInit_v2.argtypes = []
            library.nvmlInit_v2.restype = ctypes.c_int
            library.nvmlDeviceGetHandleByUUID.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
            library.nvmlDeviceGetHandleByUUID.restype = ctypes.c_int
            library.nvmlDeviceGetPcieThroughput.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
            library.nvmlDeviceGetPcieThroughput.restype = ctypes.c_int
            if library.nvmlInit_v2() == 0:
                return library
        except (OSError, AttributeError):
            continue
    return None


def read_pcie(uuid):
    """Report receive/transmit bytes per second from the GPU's perspective."""
    library = _load()
    handle = ctypes.c_void_p()
    if library is None or library.nvmlDeviceGetHandleByUUID(uuid.encode("ascii", "ignore"), ctypes.byref(handle)) != 0:
        return None, None
    rates = []
    for counter in (1, 0):  # NVML_PCIE_UTIL_RX_BYTES, NVML_PCIE_UTIL_TX_BYTES
        value = ctypes.c_uint()
        result = library.nvmlDeviceGetPcieThroughput(handle, counter, ctypes.byref(value))
        rates.append(value.value * 1024 if result == 0 else None)
    return tuple(rates)
