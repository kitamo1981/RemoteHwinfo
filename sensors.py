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

import psutil

HWINFO_SHARED_MEM_NAME = r"Global\HWiNFO_SENS_SM2"
HWINFO_SIGNATURE = b"HWiS"
HWINFO_HEADER_FMT = "<4sIIqIIIIII"
HWINFO_HEADER_SIZE = struct.calcsize(HWINFO_HEADER_FMT)
HWINFO_SENSOR_FMT = "<II128s128s"
HWINFO_SENSOR_MIN_SIZE = struct.calcsize(HWINFO_SENSOR_FMT)
HWINFO_READING_FMT = "<III128s128s16sdddd"
HWINFO_READING_MIN_SIZE = struct.calcsize(HWINFO_READING_FMT)
HWINFO_MAX_BUFFER = 16 * 1024 * 1024

READING_TEMP = 1
READING_VOLT = 2
READING_FAN = 3
READING_CURRENT = 4
READING_POWER = 5
READING_CLOCK = 6

CPU_TEMP_LABELS = (
    "core (tdie)",
    "core (tctl/tdie)",
    "cpu package",
    "cpu (tctl/tdie)",
    "core (tctl)",
    "core max",
    "cpu die (average)",
    "core",
    "core average",
)
GPU_TEMP_LABELS = ("gpu core", "gpu temperature", "gpu package", "gpu vr soc")


def _finite_number(value, low=None, high=None):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return None
    if low is not None and value < low:
        return None
    if high is not None and value > high:
        return None
    return float(value)


def _decode_cstr(raw):
    text = raw.split(b"\x00", 1)[0]
    for encoding in ("utf-8", "cp1250", "latin-1"):
        try:
            return text.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    return ""


def normalize_device_name(name):
    cleaned = re.sub(r"\s*\((?:r|tm)\)", "", (name or "").strip(), flags=re.IGNORECASE)
    return re.sub(r"^(nvidia|advanced micro devices|amd)\s+", "", cleaned.casefold()).strip()


def parse_hwinfo_buffer(raw):
    """Parse an HWiNFO_SENSORS_SHARED_MEM2 byte buffer into normalized sensor data."""
    if not raw or len(raw) < HWINFO_HEADER_SIZE:
        return None
    (
        signature,
        _version,
        _revision,
        _poll_time,
        sensor_offset,
        sensor_size,
        sensor_count,
        reading_offset,
        reading_size,
        reading_count,
    ) = struct.unpack_from(HWINFO_HEADER_FMT, raw, 0)
    if signature != HWINFO_SIGNATURE:
        return None

    sensors = []
    if sensor_size >= HWINFO_SENSOR_MIN_SIZE:
        for index in range(sensor_count):
            offset = sensor_offset + index * sensor_size
            if offset + HWINFO_SENSOR_MIN_SIZE > len(raw):
                break
            _sid, _inst, orig_name, user_name = struct.unpack_from(HWINFO_SENSOR_FMT, raw, offset)
            sensors.append(_decode_cstr(user_name) or _decode_cstr(orig_name))

    cpu_temps = {}
    cpu_clocks = []
    cpu_power = None
    cpu_voltage = None
    gpu_temps = {}
    gpu_clock = None
    gpu_power = None
    gpu_fan_rpm = None
    fans = []
    voltages = []
    power_items = []
    extra_temps = []

    if reading_size >= HWINFO_READING_MIN_SIZE:
        for index in range(reading_count):
            offset = reading_offset + index * reading_size
            if offset + HWINFO_READING_MIN_SIZE > len(raw):
                break
            (
                reading_type,
                sensor_index,
                _reading_id,
                orig_label,
                user_label,
                raw_unit,
                value,
                _vmin,
                _vmax,
                _vavg,
            ) = struct.unpack_from(HWINFO_READING_FMT, raw, offset)
            if _finite_number(value) is None:
                continue
            label = _decode_cstr(user_label) or _decode_cstr(orig_label)
            unit = _decode_cstr(raw_unit)
            sensor_name = sensors[sensor_index] if 0 <= sensor_index < len(sensors) else ""
            sensor_lower = sensor_name.casefold()
            label_lower = label.casefold()
            is_cpu = "cpu" in sensor_lower or "ryzen" in sensor_lower or "intel core" in sensor_lower or "pentium" in sensor_lower
            is_gpu = "gpu" in sensor_lower or "nvidia" in sensor_lower or "radeon" in sensor_lower or "geforce" in sensor_lower or "arc" in sensor_lower

            if reading_type == READING_TEMP:
                temp = _finite_number(value, 0.1, 200.0)
                if temp is None:
                    continue
                if is_cpu:
                    matched_key = label_lower
                    if re.fullmatch(r"(?:cpu )?core #?\d+(?: \(t\d+\))?", label_lower):
                        matched_key = "core"
                    if matched_key in CPU_TEMP_LABELS:
                        cpu_temps[matched_key] = max(cpu_temps.get(matched_key, 0.0), temp)
                    elif len(extra_temps) < 16:
                        extra_temps.append({"name": label, "value": round(temp, 1)})
                elif is_gpu:
                    if label_lower in GPU_TEMP_LABELS or "hot spot" not in label_lower and label_lower.startswith("gpu"):
                        key = normalize_device_name(re.sub(r"^gpu\s*\[#\d+\]:\s*", "", sensor_name, flags=re.IGNORECASE))
                        if key:
                            gpu_temps.setdefault(key, []).append(temp)
                    if len(extra_temps) < 16:
                        extra_temps.append({"name": label, "value": round(temp, 1)})
                elif len(extra_temps) < 16:
                    extra_temps.append({"name": f"{sensor_name}: {label}" if sensor_name else label, "value": round(temp, 1)})

            elif reading_type == READING_CLOCK:
                mhz = _finite_number(value, 1.0, 20000.0)
                if mhz is None:
                    continue
                if unit.casefold() == "ghz":
                    mhz *= 1000.0
                if is_cpu and ("core" in label_lower or "clock" in label_lower) and "uncore" not in label_lower:
                    cpu_clocks.append(mhz)
                elif is_gpu and ("gpu clock" in label_lower or "core clock" in label_lower) and gpu_clock is None:
                    gpu_clock = round(mhz, 1)

            elif reading_type == READING_POWER:
                watts = _finite_number(value, 0.0, 2000.0)
                if watts is None:
                    continue
                if is_cpu and ("package" in label_lower or "ppt" in label_lower or label_lower == "cpu power"):
                    if cpu_power is None:
                        cpu_power = round(watts, 1)
                elif is_gpu and ("gpu power" in label_lower or "total board power" in label_lower or "asic power" in label_lower):
                    if gpu_power is None:
                        gpu_power = round(watts, 1)
                if watts > 0 and len(power_items) < 12:
                    power_items.append({"name": label, "value": round(watts, 1)})

            elif reading_type == READING_FAN:
                rpm = _finite_number(value, 0.0, 20000.0)
                if rpm is None:
                    continue
                rpm_int = round(rpm)
                if is_gpu and gpu_fan_rpm is None and rpm_int > 0:
                    gpu_fan_rpm = rpm_int
                if len(fans) < 12 and (rpm_int > 0 or len(fans) < 6):
                    fans.append({"name": label, "rpm": rpm_int})

            elif reading_type == READING_VOLT:
                volts = _finite_number(value, 0.01, 30.0)
                if volts is None:
                    continue
                if is_cpu and ("vcore" in label_lower or "core vid" in label_lower or "svi2 tfn" in label_lower):
                    if cpu_voltage is None:
                        cpu_voltage = round(volts, 3)
                if len(voltages) < 12:
                    voltages.append({"name": label, "value": round(volts, 3)})

    cpu_temp = next((cpu_temps[k] for k in CPU_TEMP_LABELS if k in cpu_temps), None)
    return {
        "source": "HWiNFO",
        "cpu": {
            "temperature": round(cpu_temp, 1) if cpu_temp is not None else None,
            "clock_mhz": round(max(cpu_clocks), 1) if cpu_clocks else None,
            "power_w": cpu_power,
            "voltage_v": cpu_voltage,
        },
        "gpu": {
            "clock_mhz": gpu_clock,
            "power_w": gpu_power,
            "fan_rpm": gpu_fan_rpm,
            "fan_percent": None,
        },
        "gpu_temperatures": gpu_temps,
        "fans": fans,
        "temperatures": extra_temps[:12],
        "voltages": voltages,
        "power": power_items,
    }


def read_hwinfo_shared_memory():
    """Read HWiNFO64 shared memory on Windows if HWiNFO is active with Shared Memory Support enabled."""
    if os.name != "nt":
        return None
    FILE_MAP_READ = 0x0004
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.OpenFileMappingW.restype = ctypes.c_void_p
    kernel32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t]
    kernel32.MapViewOfFile.restype = ctypes.c_void_p
    kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    kernel32.UnmapViewOfFile.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    handle = kernel32.OpenFileMappingW(FILE_MAP_READ, 0, HWINFO_SHARED_MEM_NAME)
    if not handle:
        return None
    view = None
    try:
        view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 0)
        if not view:
            return None
        header_bytes = ctypes.string_at(view, HWINFO_HEADER_SIZE)
        header = struct.unpack(HWINFO_HEADER_FMT, header_bytes)
        if header[0] != HWINFO_SIGNATURE:
            return None
        sensor_end = header[4] + header[5] * header[6]
        reading_end = header[7] + header[8] * header[9]
        total_size = max(HWINFO_HEADER_SIZE, sensor_end, reading_end)
        if total_size > HWINFO_MAX_BUFFER:
            return None
        raw = ctypes.string_at(view, total_size)
        return parse_hwinfo_buffer(raw)
    except OSError:
        return None
    finally:
        if view:
            kernel32.UnmapViewOfFile(view)
        kernel32.CloseHandle(handle)


def parse_wmi_sensors(counters):
    """Parse extended sensors from LibreHardwareMonitor / OpenHardwareMonitor WMI payload."""
    if not counters:
        return None
    rows = counters.get("sensors") or []
    hardware_rows = counters.get("hardware") or []
    if not rows:
        return None

    source = counters.get("sensor_source") or "LibreHardwareMonitor"
    hardware = {row.get("Identifier", ""): row.get("Name", "") for row in hardware_rows}

    cpu_temps = {}
    cpu_clocks = []
    cpu_power = None
    cpu_voltage = None
    gpu_temps = {}
    gpu_clock = None
    gpu_power = None
    gpu_fan_rpm = None
    fans = []
    voltages = []
    power_items = []
    extra_temps = []

    for row in rows:
        label = (row.get("Name") or "").strip()
        label_lower = label.casefold()
        parent = row.get("Parent") or ""
        sensor_type = (row.get("SensorType") or "Temperature").strip().casefold()
        value = row.get("Value")
        if _finite_number(value) is None:
            continue
        is_cpu = parent.startswith(("/amdcpu/", "/intelcpu/"))
        is_gpu = parent.startswith("/gpu-")

        if sensor_type == "temperature":
            temp = _finite_number(value, 0.1, 200.0)
            if temp is None:
                continue
            if is_cpu:
                key = "core" if re.fullmatch(r"(?:cpu )?core #?\d+(?: \(t\d+\))?", label_lower) else label_lower
                if key in CPU_TEMP_LABELS:
                    cpu_temps[key] = max(cpu_temps.get(key, 0.0), temp)
            elif is_gpu and label_lower in GPU_TEMP_LABELS and parent in hardware:
                gpu_key = normalize_device_name(hardware[parent])
                gpu_temps.setdefault(gpu_key, []).append(temp)
            elif len(extra_temps) < 12:
                hw_name = hardware.get(parent, "")
                display = f"{hw_name}: {label}" if hw_name and label_lower not in hw_name.casefold() else label
                extra_temps.append({"name": display, "value": round(temp, 1)})

        elif sensor_type == "clock":
            mhz = _finite_number(value, 1.0, 20000.0)
            if mhz is None:
                continue
            if is_cpu and "bus" not in label_lower:
                cpu_clocks.append(mhz)
            elif is_gpu and "core" in label_lower and gpu_clock is None:
                gpu_clock = round(mhz, 1)

        elif sensor_type == "power":
            watts = _finite_number(value, 0.0, 2000.0)
            if watts is None:
                continue
            if is_cpu and ("package" in label_lower or "ppt" in label_lower or label_lower == "cpu"):
                if cpu_power is None:
                    cpu_power = round(watts, 1)
            elif is_gpu and ("package" in label_lower or "core" in label_lower or "gpu" in label_lower):
                if gpu_power is None:
                    gpu_power = round(watts, 1)
            if watts > 0 and len(power_items) < 12:
                power_items.append({"name": label, "value": round(watts, 1)})

        elif sensor_type == "fan":
            rpm = _finite_number(value, 0.0, 20000.0)
            if rpm is None:
                continue
            rpm_int = round(rpm)
            if is_gpu and gpu_fan_rpm is None and rpm_int > 0:
                gpu_fan_rpm = rpm_int
            if len(fans) < 12 and (rpm_int > 0 or len(fans) < 6):
                hw_name = hardware.get(parent, "")
                display = f"{hw_name}: {label}" if hw_name and is_gpu else label
                fans.append({"name": display, "rpm": rpm_int})

        elif sensor_type == "voltage":
            volts = _finite_number(value, 0.01, 30.0)
            if volts is None:
                continue
            if is_cpu and ("core" in label_lower or "vid" in label_lower or "vcore" in label_lower):
                if cpu_voltage is None:
                    cpu_voltage = round(volts, 3)
            if len(voltages) < 12:
                voltages.append({"name": label, "value": round(volts, 3)})

    cpu_temp = next((cpu_temps[k] for k in CPU_TEMP_LABELS if k in cpu_temps), None)
    return {
        "source": source,
        "cpu": {
            "temperature": round(cpu_temp, 1) if cpu_temp is not None else None,
            "clock_mhz": round(max(cpu_clocks), 1) if cpu_clocks else None,
            "power_w": cpu_power,
            "voltage_v": cpu_voltage,
        },
        "gpu": {
            "clock_mhz": gpu_clock,
            "power_w": gpu_power,
            "fan_rpm": gpu_fan_rpm,
            "fan_percent": None,
        },
        "gpu_temperatures": gpu_temps,
        "fans": fans,
        "temperatures": extra_temps,
        "voltages": voltages,
        "power": power_items,
    }


def _sysfs_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _sysfs_int(path):
    text = _sysfs_text(path)
    if not text:
        return None
    try:
        return int(text, 0)
    except ValueError:
        return None


def read_linux_sensors(root=Path("/sys/class/hwmon")):
    """Read fans, power, voltages, and extra temperatures from Linux hwmon sysfs."""
    if not root.is_dir():
        return None
    fans = []
    power_items = []
    voltages = []
    extra_temps = []
    cpu_power = None

    for chip in sorted(root.glob("hwmon*")):
        driver = _sysfs_text(chip / "name") or chip.name
        for fan in sorted(chip.glob("fan*_input")):
            rpm = _sysfs_int(fan)
            if rpm is not None and 0 <= rpm <= 20000 and len(fans) < 12:
                label = _sysfs_text(fan.with_name(fan.name.replace("_input", "_label"))) or f"{driver} {fan.name[:-6]}"
                fans.append({"name": label, "rpm": rpm})
        for pattern in ("power*_average", "power*_input"):
            for pwr in sorted(chip.glob(pattern)):
                raw = _sysfs_int(pwr)
                if raw is None or raw < 0:
                    continue
                watts = round(raw / 1_000_000.0, 1)
                if watts > 2000:
                    continue
                base = pwr.name.rsplit("_", 1)[0]
                label = _sysfs_text(pwr.with_name(f"{base}_label")) or f"{driver} {base}"
                if driver in {"k10temp", "zenpower", "coretemp", "intel_rapl"} and cpu_power is None:
                    cpu_power = watts
                if watts > 0 and len(power_items) < 12 and not any(item["name"] == label for item in power_items):
                    power_items.append({"name": label, "value": watts})
        for volt in sorted(chip.glob("in*_input")):
            raw = _sysfs_int(volt)
            if raw is None or raw <= 0:
                continue
            volts = round(raw / 1000.0, 3)
            if 0.01 <= volts <= 30.0 and len(voltages) < 12:
                label = _sysfs_text(volt.with_name(volt.name.replace("_input", "_label"))) or f"{driver} {volt.name[:-6]}"
                voltages.append({"name": label, "value": volts})
        if driver not in {"coretemp", "k10temp", "zenpower", "k8temp", "cpu_thermal"}:
            for temp_path in sorted(chip.glob("temp*_input")):
                raw = _sysfs_int(temp_path)
                if raw is None:
                    continue
                temp = round(raw / 1000.0, 1)
                if 0 < temp <= 200 and len(extra_temps) < 12:
                    label = _sysfs_text(temp_path.with_name(temp_path.name.replace("_input", "_label"))) or f"{driver} {temp_path.name[:-6]}"
                    extra_temps.append({"name": label, "value": temp})

    if not any((fans, power_items, voltages, extra_temps, cpu_power is not None)):
        return None
    return {
        "source": "hwmon",
        "cpu": {"temperature": None, "clock_mhz": None, "power_w": cpu_power, "voltage_v": None},
        "gpu": {"clock_mhz": None, "power_w": None, "fan_rpm": None, "fan_percent": None},
        "gpu_temperatures": {},
        "fans": fans,
        "temperatures": extra_temps,
        "voltages": voltages,
        "power": power_items,
    }


def read_linux_disk_health(drive_names, block_root=Path("/sys/block")):
    """Collect Linux disk health and SMART attributes from sysfs and optional smartctl."""
    results = {}
    smartctl = shutil.which("smartctl")
    for name in drive_names:
        block = block_root / name
        if not block.is_dir():
            continue
        rotational = _sysfs_int(block / "queue" / "rotational")
        sectors = _sysfs_int(block / "size")
        media_type = "HDD" if rotational == 1 else ("SSD" if rotational == 0 else None)
        bus_type = "NVMe" if name.startswith("nvme") else None
        temp = None
        hwmon_dir = block / "device" / "hwmon"
        if hwmon_dir.is_dir():
            for chip in hwmon_dir.glob("hwmon*"):
                raw = _sysfs_int(chip / "temp1_input")
                if raw is not None and 0 < raw / 1000.0 <= 150.0:
                    temp = round(raw / 1000.0, 1)
                    break

        entry = {
            "health": None,
            "media_type": media_type,
            "bus_type": bus_type,
            "size_bytes": sectors * 512 if sectors is not None else None,
            "temperature": temp,
            "wear": None,
            "power_on_hours": None,
            "read_errors": None,
            "write_errors": None,
        }

        if smartctl and re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            try:
                proc = subprocess.run(
                    [smartctl, "-j", "-H", "-A", f"/dev/{name}"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if proc.stdout.strip():
                    payload = json.loads(proc.stdout)
                    passed = (payload.get("smart_status") or {}).get("passed")
                    if passed is True:
                        entry["health"] = "Healthy"
                    elif passed is False:
                        entry["health"] = "Unhealthy"
                    smart_temp = (payload.get("temperature") or {}).get("current")
                    if _finite_number(smart_temp, 1, 150) is not None:
                        entry["temperature"] = round(float(smart_temp), 1)
                    poh = (payload.get("power_on_time") or {}).get("hours")
                    if isinstance(poh, int) and poh >= 0:
                        entry["power_on_hours"] = poh
                    nvme = payload.get("nvme_smart_health_information_log") or {}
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
        if freq and _finite_number(freq.current, 1.0, 20000.0) is not None:
            return round(float(freq.current), 1)
    except (OSError, AttributeError, RuntimeError):
        pass
    return None


def collect_sensors(wmi_counters=None, gpus=None, hwinfo=None, linux_sensors=None):
    """Merge available sensor sources into a single normalized payload for /api/status."""
    sources = []
    if hwinfo is None and os.name == "nt":
        hwinfo = read_hwinfo_shared_memory()
    if hwinfo:
        sources.append(hwinfo)

    wmi = parse_wmi_sensors(wmi_counters) if wmi_counters else None
    if wmi:
        sources.append(wmi)

    if linux_sensors is None and os.name != "nt":
        linux_sensors = read_linux_sensors()
    if linux_sensors:
        sources.append(linux_sensors)

    cpu = {"temperature": None, "clock_mhz": None, "power_w": None, "voltage_v": None}
    gpu = {"clock_mhz": None, "power_w": None, "fan_rpm": None, "fan_percent": None}
    gpu_temps = {}
    fans = []
    temperatures = []
    voltages = []
    power_items = []
    source_names = []

    for src in sources:
        if src.get("source") and src["source"] not in source_names:
            source_names.append(src["source"])
        for key in cpu:
            if cpu[key] is None and src.get("cpu", {}).get(key) is not None:
                cpu[key] = src["cpu"][key]
        for key in gpu:
            if gpu[key] is None and src.get("gpu", {}).get(key) is not None:
                gpu[key] = src["gpu"][key]
        for name, values in (src.get("gpu_temperatures") or {}).items():
            gpu_temps.setdefault(name, []).extend(values)
        if not fans and src.get("fans"):
            fans = src["fans"]
        if not temperatures and src.get("temperatures"):
            temperatures = src["temperatures"]
        if not voltages and src.get("voltages"):
            voltages = src["voltages"]
        if not power_items and src.get("power"):
            power_items = src["power"]

    # Supplement GPU telemetry from primary GPU entry (e.g. nvidia-smi or Linux amdgpu)
    for card in gpus or ():
        if gpu["clock_mhz"] is None and card.get("clock_mhz") is not None:
            gpu["clock_mhz"] = card["clock_mhz"]
        if gpu["power_w"] is None and card.get("power_w") is not None:
            gpu["power_w"] = card["power_w"]
        if gpu["fan_percent"] is None and card.get("fan_percent") is not None:
            gpu["fan_percent"] = card["fan_percent"]
        if gpu["fan_rpm"] is None and card.get("fan_rpm") is not None:
            gpu["fan_rpm"] = card["fan_rpm"]

    if cpu["clock_mhz"] is None:
        freq = _cpu_freq_fallback()
        if freq is not None:
            cpu["clock_mhz"] = freq
            if not source_names:
                source_names.append("System")

    return {
        "source": " + ".join(source_names) if source_names else None,
        "cpu": cpu,
        "gpu": gpu,
        "gpu_temperatures": gpu_temps,
        "fans": fans,
        "temperatures": temperatures,
        "voltages": voltages,
        "power": power_items,
    }
