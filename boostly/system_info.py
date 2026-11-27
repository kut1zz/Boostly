import platform
import psutil
import shutil
import os

def get_system_snapshot():
    memory = psutil.virtual_memory()
    root = os.environ.get("SystemDrive", "C:") + "\\"
    try:
        disk = shutil.disk_usage(root)
        disk_used = disk.used
        disk_total = disk.total
        disk_free = disk.free
    except OSError:
        disk_used = disk_total = disk_free = 0

    return {
        "os": f"{platform.system()} {platform.release()}",
        "cpu": platform.processor() or platform.machine(),
        "cpu_percent": psutil.cpu_percent(interval=0.15),
        "ram_percent": memory.percent,
        "ram_used": memory.used,
        "ram_total": memory.total,
        "disk_used": disk_used,
        "disk_total": disk_total,
        "disk_free": disk_free,
        "cpu_cores": psutil.cpu_count(logical=False) or 0,
        "cpu_threads": psutil.cpu_count(logical=True) or 0,
        "architecture": platform.machine() or "Unknown",
        "uptime_seconds": max(0, int(__import__("time").time() - psutil.boot_time())),
    }

def gb(value):
    return f"{value / (1024 ** 3):.1f} GB"


def get_gpu_snapshot():
    """Read NVIDIA telemetry when the optional NVML Python package is installed."""
    try:
        import pynvml
    except ImportError:
        return {"available": False, "reason": "NVIDIA sensor support is optional. Install nvidia-ml-py to enable it."}

    initialized = False
    try:
        pynvml.nvmlInit()
        initialized = True
        count = pynvml.nvmlDeviceGetCount()
        if count < 1:
            return {"available": False, "reason": "No NVIDIA GPU was detected."}
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        raw_name = pynvml.nvmlDeviceGetName(handle)
        name = raw_name.decode("utf-8", "replace") if isinstance(raw_name, bytes) else str(raw_name)
        try:
            utilization = pynvml.nvmlDeviceGetUtilizationRates(handle).gpu
        except Exception:
            utilization = None
        try:
            temperature = pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
        except Exception:
            temperature = None
        try:
            memory = pynvml.nvmlDeviceGetMemoryInfo(handle)
            memory_used = memory.used
            memory_total = memory.total
        except Exception:
            memory_used = memory_total = None
        return {
            "available": True, "name": name, "utilization": utilization,
            "temperature": temperature, "memory_used": memory_used,
            "memory_total": memory_total,
        }
    except Exception as exc:
        return {"available": False, "reason": f"GPU sensor data unavailable: {exc}"}
    finally:
        if initialized:
            try:
                pynvml.nvmlShutdown()
            except Exception:
                pass
