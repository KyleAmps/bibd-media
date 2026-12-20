"""Portable RAM/disk guardrails and process peak-RSS reporting."""

import os
import math
import shutil
import sys


class ResourceGuardError(RuntimeError):
    """Raised when a render would violate the configured machine guardrails."""


PROXY_BYTES_PER_15_SECONDS = {
    "video": 500_000,
    "audio": 100_000,
}
MINIMUM_FREE_RAM_MB_BY_TYPE = {
    "video": 1500,
    "audio": 640,
}


def minimum_free_ram_mb_for_media_type(media_type):
    try:
        return MINIMUM_FREE_RAM_MB_BY_TYPE[media_type]
    except KeyError as error:
        raise ValueError("media_type must be 'video' or 'audio'") from error


def free_ram_mb():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(status)
        global_memory_status = ctypes.WinDLL(
            "kernel32", use_last_error=True
        ).GlobalMemoryStatusEx
        global_memory_status.argtypes = [ctypes.POINTER(MemoryStatusEx)]
        global_memory_status.restype = wintypes.BOOL
        if not global_memory_status(ctypes.byref(status)):
            raise ctypes.WinError(ctypes.get_last_error())
        return status.ullAvailPhys / (1024 * 1024)
    if os.path.exists("/proc/meminfo"):
        with open("/proc/meminfo", "r", encoding="ascii") as source:
            for line in source:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024
        raise RuntimeError("MemAvailable is missing from /proc/meminfo")
    page_size = os.sysconf("SC_PAGE_SIZE")
    available_pages = os.sysconf("SC_AVPHYS_PAGES")
    return page_size * available_pages / (1024 * 1024)


def free_disk_gb(path):
    return shutil.disk_usage(path).free / (1024 ** 3)


def assert_render_resources(
    path, minimum_ram_mb=1500, minimum_disk_gb=10
):
    available_ram = free_ram_mb()
    available_disk = free_disk_gb(path)
    failures = []
    if available_ram < minimum_ram_mb:
        failures.append(
            "free RAM {:.0f} MB is below {} MB".format(
                available_ram, minimum_ram_mb
            )
        )
    if available_disk < minimum_disk_gb:
        failures.append(
            "free disk {:.2f} GB is below {} GB".format(
                available_disk, minimum_disk_gb
            )
        )
    if failures:
        raise ResourceGuardError(
            "render refused: {}; free at least the configured minimums".format(
                "; ".join(failures)
            )
        )
    return {
        "free_ram_mb": available_ram,
        "free_disk_gb": available_disk,
    }


def estimate_proxy_bytes(media_type, duration_seconds):
    if media_type not in PROXY_BYTES_PER_15_SECONDS:
        raise ValueError("media_type must be 'video' or 'audio'")
    if duration_seconds <= 0:
        raise ValueError("candidate duration must be positive")
    return math.ceil(
        PROXY_BYTES_PER_15_SECONDS[media_type]
        * duration_seconds / 15.0
    )


def assert_proxy_storage_budget(
    path,
    candidate_count,
    media_type,
    candidate_duration_seconds,
    maximum_fraction=0.1,
    free_disk_bytes=None,
):
    """Estimate worst-case proxy storage and limit it to a disk fraction."""
    if (
        not isinstance(candidate_count, int)
        or isinstance(candidate_count, bool)
        or candidate_count < 0
    ):
        raise ValueError("candidate_count must be a nonnegative integer")
    if not 0 < maximum_fraction <= 0.1:
        raise ValueError("proxy storage fraction must be in (0, 0.1]")
    if free_disk_bytes is None:
        existing_path = os.path.abspath(path)
        while not os.path.exists(existing_path):
            parent = os.path.dirname(existing_path)
            if parent == existing_path:
                raise OSError("no existing directory found for disk check")
            existing_path = parent
        if os.path.isfile(existing_path):
            existing_path = os.path.dirname(existing_path)
        free_disk_bytes = shutil.disk_usage(existing_path).free
    bytes_per_candidate = estimate_proxy_bytes(
        media_type, candidate_duration_seconds
    )
    estimated_total = candidate_count * bytes_per_candidate
    allowed_total = int(free_disk_bytes * maximum_fraction)
    if estimated_total > allowed_total:
        raise ResourceGuardError(
            "estimated proxies require {} bytes, exceeding {}% of free disk "
            "({} bytes); reduce resolution or candidate count".format(
                estimated_total, maximum_fraction * 100, allowed_total
            )
        )
    return {
        "bytes_per_candidate_estimate": bytes_per_candidate,
        "total_bytes_estimate": estimated_total,
        "allowed_bytes": allowed_total,
    }


def peak_rss_mb():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        process = kernel32.GetCurrentProcess()
        get_process_memory_info = ctypes.WinDLL(
            "psapi", use_last_error=True
        ).GetProcessMemoryInfo
        get_process_memory_info.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        get_process_memory_info.restype = wintypes.BOOL
        if not get_process_memory_info(
            process, ctypes.byref(counters), counters.cb
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return counters.PeakWorkingSetSize / (1024 * 1024)

    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return peak / (1024 * 1024)
    return peak / 1024
