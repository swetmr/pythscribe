"""What the demos read about the machine, on every platform (Linux, macOS, Windows), standard library only.

Every reading returns `(value, None)` when the platform provides it, or `(None, why)` when it does not, so a notebook
prints "unavailable" instead of failing:

    from machine import ram_gb, peak_rss_gb, describe
    ram, why = ram_gb()          # total physical memory, GB (2**30 bytes)
    peak, why = peak_rss_gb()    # this process's peak resident memory, GB
    print(describe())            # one line: OS, CPUs, RAM, Python

Sources: Linux and macOS read `resource.getrusage(RUSAGE_SELF).ru_maxrss` (KiB on Linux, bytes on macOS) and
`os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")`; Windows has neither module function, and reads the
process's `PeakWorkingSetSize` (`GetProcessMemoryInfo`) and the machine's `ullTotalPhys` (`GlobalMemoryStatusEx`)
through `ctypes`.
"""
from __future__ import annotations

import os
import platform
import sys

GB = 2**30


def _windows_peak() -> int:
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                           "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                           "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

    k32 = ctypes.WinDLL("kernel32")
    psapi = ctypes.WinDLL("psapi")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    c = PMC()
    c.cb = ctypes.sizeof(PMC)
    if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo failed")
    return int(c.PeakWorkingSetSize)


def _windows_ram() -> int:
    import ctypes

    class MSX(ctypes.Structure):  # MEMORYSTATUSEX
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                              "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]

    m = MSX()
    m.dwLength = ctypes.sizeof(MSX)
    if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)):
        raise OSError("GlobalMemoryStatusEx failed")
    return int(m.ullTotalPhys)


def peak_rss_gb() -> tuple[float | None, str | None]:
    """This process's peak resident memory in GB, or (None, why it is unavailable here)."""
    try:
        if sys.platform == "win32":
            return _windows_peak() / GB, None
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak / GB if sys.platform == "darwin" else peak * 1024 / GB, None
    except (ImportError, AttributeError, OSError, ValueError) as e:
        return None, f"unavailable on {sys.platform} ({type(e).__name__}: {e})"


def ram_gb() -> tuple[float | None, str | None]:
    """The machine's total physical memory in GB, or (None, why it is unavailable here)."""
    try:
        if sys.platform == "win32":
            return _windows_ram() / GB, None
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / GB, None
    except (ImportError, AttributeError, OSError, ValueError) as e:
        return None, f"unavailable on {sys.platform} ({type(e).__name__}: {e})"


def fmt(reading: tuple[float | None, str | None], unit: str = "GB") -> str:
    v, why = reading
    return f"{v:.1f} {unit}" if v is not None else f"({why})"


def describe() -> str:
    return (f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs, {fmt(ram_gb())} RAM; "
            f"python {platform.python_version()}")


def as_record() -> dict:
    ram, ram_why = ram_gb()
    return {"os": f"{platform.system()} {platform.machine()}", "cpus": os.cpu_count(),
            "ram_gb": None if ram is None else round(ram, 1), "ram_unavailable": ram_why,
            "python": platform.python_version()}
