"""Extended hardware sensors: HWiNFO shared memory, LHM/OHM WMI, Linux hwmon, and disk health."""
import ctypes
import json
import math
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

try:
    import psutil
except ImportError:
    if os.name == "posix":
        import linux_psutil as psutil
    else:
        raise

HWINFO_SHARED_MEM_NAME = r"Global\HWiNFO_SENS_SM2"
HWINFO_SIGNATURE = b"HWiS"
HWINFO_HEADER_FMT = "<4sIIqIIIIII"
HWINFO_HEADER_SIZE = struct.calcsize(HWINFO_HEADER_FMT)
HWINFO_SENSOR_FMT = "<II128s128s"
HWINFO_SENSOR_MIN_SIZE = struct.calcsize(HWINFO_SENSOR_FMT)
HWINFO_READING_FMT = "<III128s128s16sdddd"
HWINFO_READING_MIN_SIZE = struct.calcsize(HWINFO_READING_FMT)
HWINFO_MAX_BUFFER = 16 * 1024 * 1024

READING_TEMP, READING_VOLT, READING_FAN, READING_CURRENT, READING_POWER, READING_CLOCK = 1, 2, 3, 4, 5, 6
CPU_TEMP_LABELS = (
    "core (tdie)", "core (tctl/tdie)", "cpu package", "cpu (tctl/tdie)",
    "core (tctl)", "core max", "cpu die (average)", "core", "core average",
)
GPU_TEMP_LABELS = ("gpu core", "gpu temperature", "gpu package", "gpu vr soc")

_TRADEMARK_RE = re.compile(r"\s*\((?:r|tm)\)", re.IGNORECASE)
_VENDOR_RE = re.compile(r"^(?:nvidia|advanced micro devices|amd)\s+")
_CORE_LABEL_RE = re.compile(r"(?:cpu )?core #?\d+(?: \(t\d+\))?")
_GPU_PREFIX_RE = re.compile(r"^gpu\s*\[#\d+\]:\s*", re.IGNORECASE)
_SAFE_DEV_RE = re.compile(r"[a-zA-Z0-9_-]+")
_KERNEL32 = None
_SMARTCTL_PATH = False


def _finite(value, low=None, high=None):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return None
    if (low is not None and value < low) or (high is not None and value > high):
        return None
    return float(value)


def _decode_cstr(raw):
    text = raw.split(b"\x00", 1)[0]
    for enc in ("utf-8", "cp1250", "latin-1"):
        try:
            return text.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return ""


def normalize_device_name(name):
    return _VENDOR_RE.sub("", _TRADEMARK_RE.sub("", (name or "").strip()).casefold()).strip()


def _empty_bundle(source=None):
    return {
        "source": source,
        "cpu": {"temperature": None, "clock_mhz": None, "power_w": None, "voltage_v": None},
        "gpu": {"clock_mhz": None, "power_w": None, "fan_rpm": None, "fan_percent": None},
        "gpu_temperatures": {},
        "fans": [], "temperatures": [], "voltages": [], "power": [],
    }


def parse_hwinfo_buffer(raw):
    """Parse an HWiNFO_SENSORS_SHARED_MEM2 byte buffer into normalized sensor data."""
    if not raw or len(raw) < HWINFO_HEADER_SIZE:
        return None
    sig, _, _, _, s_off, s_size, s_cnt, r_off, r_size, r_cnt = struct.unpack_from(HWINFO_HEADER_FMT, raw, 0)
    if sig != HWINFO_SIGNATURE:
        return None

    sensors = []
    if s_size >= HWINFO_SENSOR_MIN_SIZE:
        for i in range(s_cnt):
            off = s_off + i * s_size
            if off + HWINFO_SENSOR_MIN_SIZE > len(raw):
                break
            _, _, orig, user = struct.unpack_from(HWINFO_SENSOR_FMT, raw, off)
            sensors.append(_decode_cstr(user) or _decode_cstr(orig))

    out = _empty_bundle("HWiNFO")
    cpu_temps, cpu_clocks = {}, []
    if r_size >= HWINFO_READING_MIN_SIZE:
        for i in range(r_cnt):
            off = r_off + i * r_size
            if off + HWINFO_READING_MIN_SIZE > len(raw):
                break
            rtype, sidx, _, o_lbl, u_lbl, raw_u, val, _, _, _ = struct.unpack_from(HWINFO_READING_FMT, raw, off)
            if _finite(val) is None:
                continue
            label = _decode_cstr(u_lbl) or _decode_cstr(o_lbl)
            unit = _decode_cstr(raw_u).casefold()
            sname = sensors[sidx] if 0 <= sidx < len(sensors) else ""
            sl, ll = sname.casefold(), label.casefold()
            is_cpu = any(k in sl for k in ("cpu", "ryzen", "intel core", "pentium"))
            is_gpu = any(k in sl for k in ("gpu", "nvidia", "radeon", "geforce", "arc"))

            if rtype == READING_TEMP:
                temp = _finite(val, 0.1, 200.0)
                if temp is None:
                    continue
                if is_cpu:
                    key = "core" if _CORE_LABEL_RE.fullmatch(ll) else ll
                    if key in CPU_TEMP_LABELS:
                        cpu_temps[key] = max(cpu_temps.get(key, 0.0), temp)
                    elif len(out["temperatures"]) < 12:
                        out["temperatures"].append({"name": label, "value": round(temp, 1)})
                elif is_gpu:
                    if ll in GPU_TEMP_LABELS or ("hot spot" not in ll and ll.startswith("gpu")):
                        gkey = normalize_device_name(_GPU_PREFIX_RE.sub("", sname))
                        if gkey:
                            out["gpu_temperatures"].setdefault(gkey, []).append(temp)
                    if len(out["temperatures"]) < 12:
                        out["temperatures"].append({"name": label, "value": round(temp, 1)})
                elif len(out["temperatures"]) < 12:
                    out["temperatures"].append({"name": f"{sname}: {label}" if sname else label, "value": round(temp, 1)})
            elif rtype == READING_CLOCK:
                mhz = _finite(val, 1.0, 20000.0)
                if mhz is None:
                    continue
                if unit == "ghz":
                    mhz *= 1000.0
                if is_cpu and ("core" in ll or "clock" in ll) and "uncore" not in ll:
                    cpu_clocks.append(mhz)
                elif is_gpu and ("gpu clock" in ll or "core clock" in ll) and out["gpu"]["clock_mhz"] is None:
                    out["gpu"]["clock_mhz"] = round(mhz, 1)
            elif rtype == READING_POWER:
                w = _finite(val, 0.0, 2000.0)
                if w is None:
                    continue
                if is_cpu and out["cpu"]["power_w"] is None and ("package" in ll or "ppt" in ll or ll == "cpu power"):
                    out["cpu"]["power_w"] = round(w, 1)
                elif is_gpu and out["gpu"]["power_w"] is None and any(k in ll for k in ("gpu power", "total board power", "asic power")):
                    out["gpu"]["power_w"] = round(w, 1)
                if w > 0 and len(out["power"]) < 12:
                    out["power"].append({"name": label, "value": round(w, 1)})
            elif rtype == READING_FAN:
                rpm = _finite(val, 0.0, 20000.0)
                if rpm is None:
                    continue
                rpm_i = round(rpm)
                if is_gpu and out["gpu"]["fan_rpm"] is None and rpm_i > 0:
                    out["gpu"]["fan_rpm"] = rpm_i
                if len(out["fans"]) < 12 and (rpm_i > 0 or len(out["fans"]) < 6):
                    out["fans"].append({"name": label, "rpm": rpm_i})
            elif rtype == READING_VOLT:
                v = _finite(val, 0.01, 30.0)
                if v is None:
                    continue
                if is_cpu and out["cpu"]["voltage_v"] is None and any(k in ll for k in ("vcore", "core vid", "svi2 tfn")):
                    out["cpu"]["voltage_v"] = round(v, 3)
                if len(out["voltages"]) < 12:
                    out["voltages"].append({"name": label, "value": round(v, 3)})

    cpu_temp = next((cpu_temps[k] for k in CPU_TEMP_LABELS if k in cpu_temps), None)
    out["cpu"]["temperature"] = round(cpu_temp, 1) if cpu_temp is not None else None
    out["cpu"]["clock_mhz"] = round(max(cpu_clocks), 1) if cpu_clocks else None
    return out


def _get_kernel32():
    global _KERNEL32
    if _KERNEL32 is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        k32.OpenFileMappingW.restype = ctypes.c_void_p
        k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t]
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k32.UnmapViewOfFile.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        _KERNEL32 = k32
    return _KERNEL32


def read_hwinfo_shared_memory():
    """Read HWiNFO64 shared memory on Windows if HWiNFO is active with Shared Memory Support enabled."""
    if os.name != "nt":
        return None
    k32 = _get_kernel32()
    handle = k32.OpenFileMappingW(0x0004, 0, HWINFO_SHARED_MEM_NAME)
    if not handle:
        return None
    view = None
    try:
        view = k32.MapViewOfFile(handle, 0x0004, 0, 0, 0)
        if not view:
            return None
        header = struct.unpack(HWINFO_HEADER_FMT, ctypes.string_at(view, HWINFO_HEADER_SIZE))
        if header[0] != HWINFO_SIGNATURE:
            return None
        total = max(HWINFO_HEADER_SIZE, header[4] + header[5] * header[6], header[7] + header[8] * header[9])
        return parse_hwinfo_buffer(ctypes.string_at(view, total)) if total <= HWINFO_MAX_BUFFER else None
    except OSError:
        return None
    finally:
        if view:
            k32.UnmapViewOfFile(view)
        k32.CloseHandle(handle)


def parse_wmi_sensors(counters):
    """Parse extended sensors from LibreHardwareMonitor / OpenHardwareMonitor WMI payload."""
    rows = (counters or {}).get("sensors") or []
    if not rows:
        return None
    hardware = {r.get("Identifier", ""): r.get("Name", "") for r in (counters.get("hardware") or ())}
    out = _empty_bundle(counters.get("sensor_source") or "LibreHardwareMonitor")
    cpu_temps, cpu_clocks = {}, []

    for row in rows:
        label = (row.get("Name") or "").strip()
        ll, parent = label.casefold(), row.get("Parent") or ""
        stype = (row.get("SensorType") or "Temperature").strip().casefold()
        val = row.get("Value")
        if _finite(val) is None:
            continue
        is_cpu, is_gpu = parent.startswith(("/amdcpu/", "/intelcpu/")), parent.startswith("/gpu-")

        if stype == "temperature":
            temp = _finite(val, 0.1, 200.0)
            if temp is None:
                continue
            if is_cpu:
                key = "core" if _CORE_LABEL_RE.fullmatch(ll) else ll
                if key in CPU_TEMP_LABELS:
                    cpu_temps[key] = max(cpu_temps.get(key, 0.0), temp)
            elif is_gpu and ll in GPU_TEMP_LABELS and parent in hardware:
                out["gpu_temperatures"].setdefault(normalize_device_name(hardware[parent]), []).append(temp)
            elif len(out["temperatures"]) < 12:
                hw = hardware.get(parent, "")
                out["temperatures"].append({"name": f"{hw}: {label}" if hw and ll not in hw.casefold() else label, "value": round(temp, 1)})
        elif stype == "clock":
            mhz = _finite(val, 1.0, 20000.0)
            if mhz is not None:
                if is_cpu and "bus" not in ll:
                    cpu_clocks.append(mhz)
                elif is_gpu and "core" in ll and out["gpu"]["clock_mhz"] is None:
                    out["gpu"]["clock_mhz"] = round(mhz, 1)
        elif stype == "power":
            w = _finite(val, 0.0, 2000.0)
            if w is not None:
                if is_cpu and out["cpu"]["power_w"] is None and ("package" in ll or "ppt" in ll or ll == "cpu"):
                    out["cpu"]["power_w"] = round(w, 1)
                elif is_gpu and out["gpu"]["power_w"] is None and any(k in ll for k in ("package", "core", "gpu")):
                    out["gpu"]["power_w"] = round(w, 1)
                if w > 0 and len(out["power"]) < 12:
                    out["power"].append({"name": label, "value": round(w, 1)})
        elif stype == "fan":
            rpm = _finite(val, 0.0, 20000.0)
            if rpm is not None:
                rpm_i = round(rpm)
                if is_gpu and out["gpu"]["fan_rpm"] is None and rpm_i > 0:
                    out["gpu"]["fan_rpm"] = rpm_i
                if len(out["fans"]) < 12 and (rpm_i > 0 or len(out["fans"]) < 6):
                    hw = hardware.get(parent, "")
                    out["fans"].append({"name": f"{hw}: {label}" if hw and is_gpu else label, "rpm": rpm_i})
        elif stype == "voltage":
            v = _finite(val, 0.01, 30.0)
            if v is not None:
                if is_cpu and out["cpu"]["voltage_v"] is None and any(k in ll for k in ("core", "vid", "vcore")):
                    out["cpu"]["voltage_v"] = round(v, 3)
                if len(out["voltages"]) < 12:
                    out["voltages"].append({"name": label, "value": round(v, 3)})

    cpu_temp = next((cpu_temps[k] for k in CPU_TEMP_LABELS if k in cpu_temps), None)
    out["cpu"]["temperature"] = round(cpu_temp, 1) if cpu_temp is not None else None
    out["cpu"]["clock_mhz"] = round(max(cpu_clocks), 1) if cpu_clocks else None
    return out


def _sysfs_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _sysfs_int(path):
    text = _sysfs_text(path)
    try:
        return int(text, 0) if text else None
    except ValueError:
        return None


def read_linux_sensors(root=Path("/sys/class/hwmon")):
    """Read fans, power, voltages, and extra temperatures from Linux hwmon sysfs."""
    if not root.is_dir():
        return None
    out = _empty_bundle("hwmon")
    seen_power = set()
    for chip in sorted(root.glob("hwmon*")):
        driver = _sysfs_text(chip / "name") or chip.name
        for fan in sorted(chip.glob("fan*_input")):
            rpm = _sysfs_int(fan)
            if rpm is not None and 0 <= rpm <= 20000 and len(out["fans"]) < 12:
                out["fans"].append({"name": _sysfs_text(fan.with_name(fan.name.replace("_input", "_label"))) or f"{driver} {fan.name[:-6]}", "rpm": rpm})
        for pat in ("power*_average", "power*_input"):
            for pwr in sorted(chip.glob(pat)):
                raw = _sysfs_int(pwr)
                if raw is None or raw < 0:
                    continue
                w = round(raw / 1_000_000.0, 1)
                if w > 2000:
                    continue
                base = pwr.name.rsplit("_", 1)[0]
                label = _sysfs_text(pwr.with_name(f"{base}_label")) or f"{driver} {base}"
                if driver in {"k10temp", "zenpower", "coretemp", "intel_rapl"} and out["cpu"]["power_w"] is None:
                    out["cpu"]["power_w"] = w
                if w > 0 and len(out["power"]) < 12 and label not in seen_power:
                    seen_power.add(label)
                    out["power"].append({"name": label, "value": w})
        for volt in sorted(chip.glob("in*_input")):
            raw = _sysfs_int(volt)
            if raw and 0.01 <= raw / 1000.0 <= 30.0 and len(out["voltages"]) < 12:
                out["voltages"].append({"name": _sysfs_text(volt.with_name(volt.name.replace("_input", "_label"))) or f"{driver} {volt.name[:-6]}", "value": round(raw / 1000.0, 3)})
        if driver not in {"coretemp", "k10temp", "zenpower", "k8temp", "cpu_thermal"}:
            for tp in sorted(chip.glob("temp*_input")):
                raw = _sysfs_int(tp)
                if raw is not None and 0 < raw / 1000.0 <= 200 and len(out["temperatures"]) < 12:
                    out["temperatures"].append({"name": _sysfs_text(tp.with_name(tp.name.replace("_input", "_label"))) or f"{driver} {tp.name[:-6]}", "value": round(raw / 1000.0, 1)})
    return out if any((out["fans"], out["power"], out["voltages"], out["temperatures"], out["cpu"]["power_w"] is not None)) else None


def read_linux_disk_health(drive_names, block_root=Path("/sys/block")):
    """Collect Linux disk health and SMART attributes from sysfs and optional smartctl."""
    global _SMARTCTL_PATH
    if _SMARTCTL_PATH is False:
        _SMARTCTL_PATH = shutil.which("smartctl")
    results = {}
    for name in drive_names:
        block = block_root / name
        if not block.is_dir():
            continue
        rot, sectors = _sysfs_int(block / "queue" / "rotational"), _sysfs_int(block / "size")
        temp = None
        hwmon = block / "device" / "hwmon"
        if hwmon.is_dir():
            for chip in hwmon.glob("hwmon*"):
                raw = _sysfs_int(chip / "temp1_input")
                if raw is not None and 0 < raw / 1000.0 <= 150.0:
                    temp = round(raw / 1000.0, 1)
                    break
        entry = {
            "health": None, "media_type": "HDD" if rot == 1 else ("SSD" if rot == 0 else None),
            "bus_type": "NVMe" if name.startswith("nvme") else None,
            "size_bytes": sectors * 512 if sectors is not None else None,
            "temperature": temp, "wear": None, "power_on_hours": None, "read_errors": None, "write_errors": None,
        }
        if _SMARTCTL_PATH and _SAFE_DEV_RE.fullmatch(name):
            try:
                proc = subprocess.run([_SMARTCTL_PATH, "-j", "-H", "-A", f"/dev/{name}"], capture_output=True, text=True, timeout=3, check=False)
                if proc.stdout.strip():
                    p = json.loads(proc.stdout)
                    passed = (p.get("smart_status") or {}).get("passed")
                    if passed is not None:
                        entry["health"] = "Healthy" if passed else "Unhealthy"
                    stemp = _finite((p.get("temperature") or {}).get("current"), 1, 150)
                    if stemp is not None:
                        entry["temperature"] = round(stemp, 1)
                    poh = (p.get("power_on_time") or {}).get("hours")
                    if isinstance(poh, int) and poh >= 0:
                        entry["power_on_hours"] = poh
                    nvme = p.get("nvme_smart_health_information_log") or {}
                    if isinstance(nvme.get("percentage_used"), (int, float)):
                        entry["wear"] = int(nvme["percentage_used"])
                    if isinstance(nvme.get("media_errors"), int):
                        entry["read_errors"] = nvme["media_errors"]
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        results[name] = entry
    return results


def _cpu_freq_fallback():
    try:
        freq = psutil.cpu_freq()
        if freq and _finite(freq.current, 1.0, 20000.0) is not None:
            return round(float(freq.current), 1)
    except (OSError, AttributeError, RuntimeError):
        pass
    return None


def collect_sensors(wmi_counters=None, gpus=None, hwinfo=None, linux_sensors=None):
    """Merge available sensor sources into a single normalized payload for /api/status."""
    if hwinfo is None and os.name == "nt":
        hwinfo = read_hwinfo_shared_memory()
    if linux_sensors is None and os.name != "nt":
        linux_sensors = read_linux_sensors()
    sources = [s for s in (hwinfo, parse_wmi_sensors(wmi_counters) if wmi_counters else None, linux_sensors) if s]

    out, source_names = _empty_bundle(), []
    for src in sources:
        if src.get("source") and src["source"] not in source_names:
            source_names.append(src["source"])
        for group in ("cpu", "gpu"):
            for k in out[group]:
                if out[group][k] is None and (src.get(group) or {}).get(k) is not None:
                    out[group][k] = src[group][k]
        for name, vals in (src.get("gpu_temperatures") or {}).items():
            out["gpu_temperatures"].setdefault(name, []).extend(vals)
        for field in ("fans", "temperatures", "voltages", "power"):
            if not out[field] and src.get(field):
                out[field] = src[field]

    for card in gpus or ():
        for k in ("clock_mhz", "power_w", "fan_percent", "fan_rpm"):
            if out["gpu"][k] is None and card.get(k) is not None:
                out["gpu"][k] = card[k]

    if out["cpu"]["clock_mhz"] is None:
        freq = _cpu_freq_fallback()
        if freq is not None:
            out["cpu"]["clock_mhz"] = freq
            if not source_names:
                source_names.append("System")

    out["source"] = " + ".join(source_names) if source_names else None
    return out
