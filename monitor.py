"""Local network performance dashboard."""
import argparse
import csv
import hashlib
import ipaddress
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

try:
    import psutil
except ImportError:
    if os.name == "posix":
        import linux_psutil as psutil
    else:
        raise
from fleet import FleetManager, validate_fleet_config
from gpu_detect import integrated_gpu_model, linux_detect_gpus, windows_classify_gpus
from history_alerts import AlertEngine, MetricHistory, validate_alert_config
from hourly_disks import DiskMeasurements
from disk_trace import DiskProcessTrace
from nvml_pcie import read_pcie
from process_disk_io import ProcessDiskIO
from sensors import collect_sensors, read_linux_disk_health
from ssh_terminal import TerminalSessions, TerminalSettings, handle_terminal
from windows_worker import WindowsMetricsWorker, parse_smart_payload

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "konfiguracja.json"
PORT = 8780
LAN_RANGES = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/terminal.js": ("terminal.js", "text/javascript; charset=utf-8"),
    "/terminal.css": ("terminal.css", "text/css; charset=utf-8"),
    "/vendor/xterm.js": ("vendor/xterm/xterm.js", "text/javascript; charset=utf-8"),
    "/vendor/addon-fit.js": ("vendor/xterm/addon-fit.js", "text/javascript; charset=utf-8"),
    "/vendor/xterm.css": ("vendor/xterm/xterm.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/hardware.js": ("hardware.js", "text/javascript; charset=utf-8"),
    "/hardware-atlas.png": ("hardware-atlas.png", "image/png"),
    "/storage.js": ("storage.js", "text/javascript; charset=utf-8"),
    "/storage-board.png": ("storage-board.png", "image/png"),
    "/cpu-wafer.png": ("cpu-wafer.png", "image/png"),
    "/cpu-package.png": ("cpu-package.png", "image/png"),
    "/apu-links.js": ("apu-links.js", "text/javascript; charset=utf-8"),
    "/pcb-texture.png": ("pcb-texture.png", "image/png"),
    "/apu-board.png": ("apu-board.png", "image/png"),
    "/desktop-gpu.png": ("desktop-gpu.png", "image/png"),
    "/pcie-links.js": ("pcie-links.js", "text/javascript; charset=utf-8"),
    "/fleet.js": ("fleet.js", "text/javascript; charset=utf-8"),
    "/fleet.css": ("fleet.css", "text/css; charset=utf-8"),
}


def load_config(path):
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    # Accept the obsolete access_code field in existing configurations.
    if not isinstance(data, dict) or set(data) - {"host_ip", "viewer_ips", "access_code", "ssh_terminal", "alerts", "fleet"}:
        raise ValueError("Użyj pól host_ip, viewer_ips, ssh_terminal i opcjonalnie alerts oraz fleet.")
    host = data.get("host_ip")
    viewers = data.get("viewer_ips", [])
    if host is not None and not isinstance(host, str):
        raise ValueError("host_ip musi być adresem IPv4 zapisanym jako tekst lub null.")
    if not isinstance(viewers, list) or not all(isinstance(ip, str) for ip in viewers):
        raise ValueError("viewer_ips musi być listą adresów IPv4 zapisanych jako tekst.")
    validate_alert_config(data.get("alerts"))
    validate_fleet_config(data.get("fleet"))
    return (ipaddress.IPv4Address(host) if host is not None else None,
            frozenset(map(ipaddress.IPv4Address, viewers)),
            TerminalSettings.load(data.get("ssh_terminal"), path))


def _read_config_dict(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_alert_config(path):
    return validate_alert_config(_read_config_dict(path).get("alerts"))


def load_fleet_config(path):
    try:
        return validate_fleet_config(_read_config_dict(path).get("fleet"))
    except ValueError:
        return []


def local_networks():
    active = psutil.net_if_stats()
    interfaces = {}
    for name, addresses in psutil.net_if_addrs().items():
        if name in active and not active[name].isup:
            continue
        for address in addresses:
            if address.family != socket.AF_INET or not address.netmask:
                continue
            ip = ipaddress.IPv4Address(address.address)
            if ip.is_loopback or any(ip in network for network in LAN_RANGES):
                network = ipaddress.IPv4Network((str(ip), address.netmask), strict=False)
                interfaces[ip] = (name, network)
    return interfaces


def read_rates(current, previous, seconds, fields):
    if current is None or previous is None or seconds <= 0:
        return None
    return [round(max(0, getattr(current, field) - getattr(previous, field)) / seconds) for field in fields]


def read_gpus():
    executable = shutil.which("nvidia-smi")
    if not executable and os.name == "nt":
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        if candidate.is_file():
            executable = str(candidate)
    if not executable:
        return []
    query = "uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,clocks.current.graphics,fan.speed"
    result = subprocess.run(
        [executable, f"--query-gpu={query}", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, errors="replace", timeout=4, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    def number(value):
        return int(value) if value.isdecimal() else None

    def decimal_number(value):
        try:
            parsed = float(value)
        except ValueError:
            return None
        return round(parsed, 1) if math.isfinite(parsed) else None

    gpus = []
    for row in csv.reader(result.stdout.splitlines(), skipinitialspace=True):
        if len(row) >= 6:
            uuid, name, usage, used, total, temperature = (field.strip() for field in row[:6])
            power_w = decimal_number(row[6].strip()) if len(row) > 6 else None
            clock_mhz = decimal_number(row[7].strip()) if len(row) > 7 else None
            fan_percent = number(row[8].strip()) if len(row) > 8 else None
            rx, tx = read_pcie(uuid)
            gpus.append(dict(
                name=name, usage=number(usage), used=number(used),
                total=number(total), temperature=number(temperature),
                power_w=power_w, clock_mhz=clock_mhz, fan_percent=fan_percent,
                pcie_rx=rx, pcie_tx=tx,
            ))
    return gpus


def synology_model():
    for path in (Path("/etc.defaults/synoinfo.conf"), Path("/etc/synoinfo.conf")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r'^upnpmodelname="([^"]+)"', text, re.MULTILINE)
        if match and match.group(1).strip():
            return match.group(1).strip()
    return ""


def cpu_model():
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            return ""
    fallback = ""
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            name, _, value = line.partition(":")
            key, val = name.strip().lower(), value.strip()
            if key == "model name" and val:
                return val
            if key in ("model", "hardware", "processor") and val and not fallback:
                fallback = val
    except OSError:
        pass
    syno = synology_model()
    if syno and fallback and syno.lower() not in fallback.lower():
        return f"Synology {syno} ({fallback})"
    return fallback or (f"Synology {syno}" if syno else "")


def windows_core_groups():
    import ctypes
    from ctypes import wintypes

    class ProcessorInfo(ctypes.Structure):
        _fields_ = [("mask", ctypes.c_size_t), ("relationship", wintypes.DWORD),
                    ("details", ctypes.c_uint64 * 2)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if kernel.GetActiveProcessorGroupCount() != 1:
        return []
    get_info = kernel.GetLogicalProcessorInformation
    get_info.argtypes = [ctypes.POINTER(ProcessorInfo), ctypes.POINTER(wintypes.DWORD)]
    get_info.restype = wintypes.BOOL
    size = wintypes.DWORD()
    get_info(None, ctypes.byref(size))
    count = size.value // ctypes.sizeof(ProcessorInfo)
    if not count:
        return []
    records = (ProcessorInfo * count)()
    if not get_info(records, ctypes.byref(size)):
        return []
    masks = [record.mask for record in records if record.relationship == 0 and record.mask]
    active_bits = sorted({bit for mask in masks for bit in range(64) if mask & (1 << bit)})
    return sorted(tuple(index for index, bit in enumerate(active_bits) if mask & (1 << bit)) for mask in masks)


def physical_loads(logical_loads, groups):
    if not groups or sorted(index for group in groups for index in group) != list(range(len(logical_loads))):
        return None
    return [round(sum(logical_loads[index] for index in group) / len(group), 1) for group in groups]


def linux_core_groups():
    groups = {}
    try:
        ids = re.findall(r"^cpu(\d+)\s", Path("/proc/stat").read_text(), re.MULTILINE)
        for index, cpu_id in enumerate(ids):
            siblings = Path(f"/sys/devices/system/cpu/cpu{cpu_id}/topology/thread_siblings_list").read_text().strip()
            groups.setdefault(siblings, []).append(index)
    except OSError:
        return []
    return list(groups.values())


def physical_disk_id(name):
    match = re.search(r"PhysicalDrive(\d+)$", name, re.IGNORECASE)
    return f"PhysicalDrive{int(match[1])}" if match else name


def windows_json(command):
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
         "$ErrorActionPreference = 'Stop'; " + command],
        capture_output=True, encoding="utf-8-sig", timeout=8, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return json.loads(result.stdout)


def read_disk_inventory():
    disks = windows_json(
        "$disks = @(Get-CimInstance Win32_DiskDrive | Select-Object DeviceID, Model); "
        "ConvertTo-Json -InputObject $disks -Compress"
    )
    return {
        physical_disk_id(item["DeviceID"]): (item["Model"] or "").strip()
        for item in disks if item["DeviceID"]
    }


def read_gpu_identifiers():
    cards = windows_json(
        "$cards = @(Get-PnpDevice -Class Display -PresentOnly | ForEach-Object { "
        "$id = Get-PnpDeviceProperty -InstanceId $_.InstanceId "
        "-KeyName '{60B193CB-5276-4D0F-96FC-F173ABAD3EC6} 2' -ErrorAction SilentlyContinue; "
        "[pscustomobject]@{name = $_.FriendlyName; device = $_.InstanceId; "
        "luid = $(if ($id -and $id.Data) { ([uint64]$id.Data).ToString('x16') })} }); "
        "ConvertTo-Json -InputObject $cards -Compress"
    )
    return cards


def gpu_process_counters():
    return windows_json(
        "$engines = $null; $memory = $null; $adapters = $null; $sensors = @(); $hardware = @(); "
        "try { $engines = @(Get-CimInstance Win32_PerfRawData_GPUPerformanceCounters_GPUEngine | "
        "Select-Object Name, RunningTime, Timestamp_Sys100NS) } catch {}; "
        "try { $memory = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory | "
        "Select-Object Name, DedicatedUsage) } catch {}; "
        "try { $adapters = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory | "
        "Select-Object Name, DedicatedUsage, SharedUsage) } catch {}; "
        "try { $sensors = @(Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor "
        "-Filter \"SensorType='Temperature'\" | Select-Object Name, Parent, Value); "
        "$hardware = @(Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Hardware | Select-Object Name, Identifier) } catch {}; "
        "ConvertTo-Json -InputObject @{engines = $engines; memory = $memory; adapters = $adapters; "
        "sensors = $sensors; hardware = $hardware} -Depth 3 -Compress"
    )


LUID = re.compile(r"luid_0x([\da-f]+)_0x([\da-f]+)", re.IGNORECASE)


def adapter_luid(name):
    match = LUID.search(name or "")
    return f"{int(match[1], 16):08x}{int(match[2], 16):08x}" if match else None


def gpu_process_usage(counters, previous_engines):
    engine_data = counters["engines"]
    memory_data = counters["memory"]
    engines = {} if engine_data is not None else None
    usage = {} if engines is not None and previous_engines is not None else None
    memory = {} if memory_data is not None else None
    adapter_engines = {}
    adapters = {}
    for row in engine_data or []:
        name = row["Name"]
        pid = re.match(r"pid_(\d+)_", name or "")
        if not pid or row["RunningTime"] is None or row["Timestamp_Sys100NS"] is None:
            continue
        running, timestamp = int(row["RunningTime"]), int(row["Timestamp_Sys100NS"])
        engines[name] = (running, timestamp)
        if usage is not None and name in previous_engines:
            old_running, old_timestamp = previous_engines[name]
            if timestamp > old_timestamp and running >= old_running:
                process = int(pid[1])
                active = min(100, 100 * (running - old_running) / (timestamp - old_timestamp))
                usage[process] = max(usage.get(process, 0), active)
                engine = re.search(r"_phys_\d+_eng_\d+", name)
                adapter = adapter_luid(name)
                if adapter and engine:
                    key = (adapter, engine[0])
                    adapter_engines[key] = adapter_engines.get(key, 0) + active
                    processes = adapters.setdefault(adapter, {}).setdefault("processes", {})
                    processes[process] = max(processes.get(process, 0), active)
    for row in memory_data or []:
        pid = re.match(r"pid_(\d+)_", row["Name"] or "")
        if pid and row["DedicatedUsage"]:
            process = int(pid[1])
            memory[process] = memory.get(process, 0) + int(row["DedicatedUsage"])
    for (adapter, _), load in adapter_engines.items():
        metrics = adapters.setdefault(adapter, {})
        metrics["usage"] = max(metrics.get("usage", 0), round(min(100, load), 1))
    for row in counters.get("adapters") or []:
        adapter = adapter_luid(row["Name"])
        if adapter:
            metrics = adapters.setdefault(adapter, {})
            for field, key in (("DedicatedUsage", "dedicated_bytes"), ("SharedUsage", "shared_bytes")):
                if row.get(field) is not None:
                    metrics[key] = metrics.get(key, 0) + int(row[field])
            if "dedicated_bytes" in metrics:
                metrics["used"] = metrics["dedicated_bytes"] / 1048576
    return {"gpu": usage, "vram": memory}, engines, adapters


def device_name(name):
    return re.sub(r"^(nvidia|advanced micro devices|amd)\s+", "", (name or "").strip().casefold())


def temperature_device_name(name):
    return device_name(re.sub(r"\s*\((?:r|tm)\)", "", name or "", flags=re.IGNORECASE))


def valid_temperature(value):
    return isinstance(value, (int, float)) and math.isfinite(value) and 0 < value <= 200


def read_temperatures(counters):
    cpu_labels = ("core (tdie)", "core (tctl/tdie)", "cpu package", "core (tctl)",
                  "core max", "core", "core average")
    gpu_labels = ("gpu core", "gpu package")
    cpu = {}
    gpu = {}
    hardware = {row["Identifier"]: row["Name"] for row in counters.get("hardware") or []}
    for row in counters.get("sensors") or []:
        label = (row["Name"] or "").casefold()
        parent = row["Parent"] or ""
        value = row["Value"]
        if not valid_temperature(value):
            continue
        if parent.startswith(("/amdcpu/", "/intelcpu/")):
            if re.fullmatch(r"(?:cpu )?core #?\d+(?: \(t\d+\))?", label):
                label = "core"
            if label in cpu_labels:
                readings = cpu.setdefault(parent, {})
                readings[label] = max(readings.get(label, 0), value)
        if parent.startswith("/gpu-") and label in gpu_labels and parent in hardware:
            gpu.setdefault(parent, {})[label] = value
    gpu_by_name = {}
    for parent, readings in gpu.items():
        name = temperature_device_name(hardware[parent])
        value = next(readings[label] for label in gpu_labels if label in readings)
        gpu_by_name.setdefault(name, []).append(value)
    cpu_value = max((next(readings[label] for label in cpu_labels if label in readings)
                     for readings in cpu.values()), default=None)
    return cpu_value, gpu_by_name


def gpu_temperature(temperatures, *names):
    keys = {temperature_device_name(name) for name in names if name}
    readings = [value for key in keys for value in temperatures.get(key, ())]
    return readings[0] if len(readings) == 1 else None


def merge_gpu_metrics(gpus, identifiers, adapters, temperatures):
    result = []
    known = {device_name(gpu["name"]) for gpu in gpus}
    # WDDM can still identify NVIDIA cards while nvidia-smi is unavailable.
    fallback = [dict(name=card["name"], usage=None, used=None, total=None, temperature=None)
                for card in identifiers if (card.get("device") or "").upper().startswith("PCI\\VEN_10DE&")
                and card.get("name") and device_name(card["name"]) not in known]
    for gpu in [*gpus, *fallback]:
        name = device_name(gpu["name"])
        matching = [card["luid"] for card in identifiers if device_name(card["name"]) == name and card.get("luid")]
        extra = adapters.get(matching[0], {}) if len(matching) == 1 else {}
        values = [value for value in (gpu["usage"], extra.get("usage")) if value is not None]
        used = extra.get("used") if extra.get("used") is not None else gpu["used"]
        temperature = gpu["temperature"]
        if not valid_temperature(temperature):
            temperature = gpu_temperature(temperatures, gpu["name"])
        result.append(dict(gpu, usage=max(values, default=None), used=used, temperature=temperature))
    return result


def windows_integrated_gpu(model, cards, adapters, temperatures):
    candidates = []
    for card in cards:
        name = (card.get("name") or "").strip()
        device = (card.get("device") or "").upper()
        if not device.startswith("PCI\\"):
            continue
        if re.match(r"PCI\\VEN_8086&DEV_9BA8(?:&|$)", device):
            candidates.append(("Intel UHD Graphics 610", card))
        elif device.startswith("PCI\\VEN_8086&"):
            intel_name = re.sub(r"\s*\((?:r|tm)\)", "", name, flags=re.IGNORECASE)
            if re.fullmatch(r"Intel (?:UHD|HD) Graphics(?: \d+)?|Intel Iris Xe Graphics",
                            intel_name, re.IGNORECASE):
                if intel_name.casefold() == "intel uhd graphics" and model == "Intel UHD Graphics 610":
                    intel_name = model
                candidates.append((intel_name, card))
        elif device.startswith("PCI\\VEN_1002&"):
            normalized = device_name(name)
            generic_radeon = normalized in {"radeon(tm) graphics", "radeon graphics"}
            phoenix = device.startswith("PCI\\VEN_1002&DEV_15BF&")
            if "780m" in normalized or (model == "Radeon 780M" and (phoenix or generic_radeon)):
                candidates.append(("Radeon 780M", card))

    if model:
        candidates = [candidate for candidate in candidates if candidate[0].casefold() == model.casefold()]
    if not candidates:
        return dict(name=model, temperature=gpu_temperature(temperatures, model)) if model else None
    if len(candidates) > 1:
        return {"name": model} if model else None
    name, card = candidates[0]
    luid = card.get("luid")
    metrics = adapters.get(luid, {})
    # Some drivers omit the display LUID. Use counters only if there is one possible adapter.
    if not luid and len(cards) == 1 and len(adapters) == 1:
        metrics = next(iter(adapters.values()))
    return dict(metrics, name=name, temperature=gpu_temperature(temperatures, name, card.get("name")))


def sysfs_text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def linux_disk_inventory(root=Path("/sys/block")):
    disks = {}
    for disk in root.glob("*"):
        device = disk / "device"
        # Whole drives have a backing device. Loop, device-mapper, md and zram do not.
        if not device.is_dir() or (disk / "partition").is_file():
            continue
        disks[disk.name] = sysfs_text(device / "model") or sysfs_text(device / "name")
    return disks


def sysfs_int(path):
    try:
        return int(sysfs_text(path), 0)
    except ValueError:
        return None


def hwmon_temperature(path):
    raw = sysfs_int(path)
    value = raw / 1000 if raw is not None else None
    return value if valid_temperature(value) else None


def linux_cpu_temperature(root=Path("/sys/class/hwmon"), thermal_root=Path("/sys/class/thermal")):
    chips = []
    for chip in root.glob("hwmon*"):
        driver = sysfs_text(chip / "name")
        if driver not in {"coretemp", "k10temp", "zenpower", "k8temp", "cpu_thermal", "soc_thermal"}:
            continue
        package, cores = [], []
        for sensor in chip.glob("temp*_input"):
            label = sysfs_text(sensor.with_name(sensor.name.replace("_input", "_label"))).casefold()
            value = hwmon_temperature(sensor)
            if value is None:
                continue
            if driver == "coretemp":
                (package if label.startswith("package id ") else cores).append(value)
            elif driver in {"k10temp", "zenpower"}:
                if label == "tdie":
                    package.append(value)
                elif label == "tctl" or (not label and sensor.name == "temp1_input"):
                    cores.append(value)
            else:
                cores.append(value)
        if package or cores:
            chips.append(max(package or cores))
    if chips:
        return max(chips)
    preferred, other = [], []
    if thermal_root.is_dir():
        for zone in sorted(thermal_root.glob("thermal_zone*")):
            value = hwmon_temperature(zone / "temp")
            if value is None:
                continue
            ztype = sysfs_text(zone / "type").casefold()
            if any(k in ztype for k in ("x86_pkg", "cpu", "soc", "core", "tctl", "tdie", "acpitz")):
                preferred.append(value)
            else:
                other.append(value)
    return max(preferred or other, default=None)


def linux_integrated_gpu(model, root=Path("/sys/class/drm")):
    radeon = model == "Radeon 780M"
    pci_id = (0x1002, 0x15bf) if radeon else (0x8086, 0x9ba8)
    devices = [card / "device" for card in root.glob("card*") if re.fullmatch(r"card\d+", card.name)]
    for device in devices:
        if (sysfs_int(device / "vendor"), sysfs_int(device / "device")) != pci_id:
            continue
        drivers = {"amdgpu"} if radeon else {"i915", "xe"}
        temperature = next((value for chip in (device / "hwmon").glob("hwmon*")
                            if sysfs_text(chip / "name") in drivers
                            if (value := hwmon_temperature(chip / "temp1_input")) is not None), None)
        metrics = {"temperature": temperature}
        if radeon:
            metrics.update(usage=sysfs_int(device / "gpu_busy_percent"),
                           gtt_bytes=sysfs_int(device / "mem_info_gtt_used"),
                           dedicated_bytes=sysfs_int(device / "mem_info_vram_used"))
        return metrics
    return {}


class Monitor:
    def __init__(self, interface, alert_config=None):
        self.interface = interface
        self.host = socket.gethostname()
        self.cpu_model = cpu_model()
        self.igpu_model = integrated_gpu_model(self.cpu_model)
        self.cores = psutil.cpu_count() or 1
        self.core_groups = windows_core_groups() if os.name == "nt" else linux_core_groups()
        self.snapshot = None
        self.gpus = []
        self.volumes = []
        self.disk_inventory = {}
        self.disk_health = {}
        self.disk_lock = threading.Lock()
        self.disk_measurements = DiskMeasurements()
        self.disk_readings = {}
        self.gpu_processes = {"gpu": None, "vram": None}
        self.gpu_identifiers = []
        self.video_controllers = []
        self.windows_counters = None
        self.windows_metrics = ({}, None, {})
        self.sensors_data = None
        self.previous_processes = {}
        self.process_sampled_at = None
        self.process_disk_io = ProcessDiskIO()
        self.disk_process_trace = DiskProcessTrace(ROOT)
        self.windows_worker = WindowsMetricsWorker() if os.name == "nt" else None
        self.history = MetricHistory(max_seconds=3600)
        self.alerts = AlertEngine(alert_config)

    def start(self):
        for worker in (self.collect, self.collect_gpus, self.collect_volumes,
                       self.collect_disk_health, self.disk_process_trace.run):
            threading.Thread(target=worker, daemon=True).start()
        if os.name == "nt":
            threading.Thread(target=self.collect_disk_inventory, daemon=True).start()
            threading.Thread(target=self.collect_gpu_processes, daemon=True).start()

    def close(self):
        self.disk_process_trace.stop()
        if self.windows_worker is not None:
            self.windows_worker.close()

    def collect_gpu_processes(self):
        previous = None
        while True:
            try:
                counters = self.windows_worker.query("metrics", timeout=10.0) if self.windows_worker else None
                if counters is None:
                    counters = gpu_process_counters()
                self.windows_counters = counters
                self.gpu_processes, previous, adapters = gpu_process_usage(counters, previous)
                cpu_temp, gpu_temps = read_temperatures(counters)
                self.windows_metrics = (adapters, cpu_temp, gpu_temps)
            except (OSError, ValueError, subprocess.SubprocessError):
                self.windows_counters = None
                self.gpu_processes, previous = {"gpu": None, "vram": None}, None
                self.windows_metrics = ({}, None, {})
            time.sleep(4)

    def collect_disk_inventory(self):
        while True:
            payload = self.windows_worker.query("inventory", timeout=12.0) if self.windows_worker else None
            if payload is not None:
                disks = payload.get("disks") or []
                self.disk_inventory = {
                    physical_disk_id(item["DeviceID"]): (item.get("Model") or "").strip()
                    for item in disks if item.get("DeviceID")
                }
                self.gpu_identifiers = payload.get("cards") or []
                self.video_controllers = payload.get("controllers") or []
            else:
                try:
                    self.disk_inventory = read_disk_inventory()
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
                try:
                    self.gpu_identifiers = read_gpu_identifiers()
                except (OSError, ValueError, subprocess.SubprocessError):
                    self.gpu_identifiers = []
            time.sleep(60)

    def collect_disk_health(self):
        while True:
            try:
                if os.name == "nt" and self.windows_worker is not None:
                    payload = self.windows_worker.query("smart", timeout=12.0)
                    if payload is not None:
                        self.disk_health = parse_smart_payload(payload)
                elif os.name != "nt":
                    inv = linux_disk_inventory()
                    self.disk_health = read_linux_disk_health(sorted(inv.keys()))
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            time.sleep(60)

    def collect_gpus(self):
        while True:
            try:
                self.gpus = read_gpus()
            except (OSError, subprocess.SubprocessError):
                self.gpus = []
            time.sleep(3)

    def collect_volumes(self):
        while True:
            volumes = []
            try:
                for volume in psutil.disk_partitions():
                    if not volume.fstype:
                        continue
                    try:
                        usage = psutil.disk_usage(volume.mountpoint)
                    except OSError:
                        continue
                    volumes.append(dict(name=volume.mountpoint, used=usage.used, total=usage.total))
            except OSError:
                pass
            self.volumes = volumes
            time.sleep(15)

    def processes(self, seconds):
        rows = []
        samples = {}
        changes = {}
        sampled_at = time.time()
        # A fresh iterator cache avoids retaining a process object after PID reuse.
        psutil.process_iter.cache_clear()
        fields = ["pid", "name", "create_time", "cpu_times", "memory_info"]
        if hasattr(psutil.Process, "io_counters"):
            fields.append("io_counters")
        for process in psutil.process_iter(fields):
            info = process.info
            times = info["cpu_times"]
            cpu_total = times.user + times.system if times is not None else None
            io = info.get("io_counters")
            read_total = getattr(io, "read_bytes", -1)
            write_total = getattr(io, "write_bytes", -1)
            cpu = write = None
            if info["pid"] != 0 and info["create_time"] is not None:
                key = (info["pid"], info["create_time"])
                previous_cpu, previous_read, previous_write = self.previous_processes.get(key, (None, -1, -1))
                if seconds > 0 and cpu_total is not None and previous_cpu is not None:
                    cpu = round(min(100, max(0, (cpu_total - previous_cpu) * 100 / (seconds * self.cores))), 1)
                if seconds > 0 and 0 <= previous_write <= write_total:
                    write = round((write_total - previous_write) / seconds)
                if (key not in self.previous_processes and self.process_sampled_at is not None
                        and self.process_sampled_at <= key[1]):
                    # The process started during the current measurement interval.
                    previous_read = previous_write = 0
                read_delta = read_total - previous_read if 0 <= previous_read <= read_total else 0
                write_delta = write_total - previous_write if 0 <= previous_write <= write_total else 0
                if read_delta or write_delta:
                    changes[key] = (info["name"], read_delta, write_delta)
                samples[key] = (cpu_total, read_total, write_total)
            memory = info["memory_info"]
            rows.append(dict(pid=info["pid"], name=info["name"], cpu=cpu,
                             ram=memory.rss if memory is not None else None, write=write))
        self.previous_processes = samples
        self.process_sampled_at = sampled_at
        self.process_disk_io.update(time.monotonic(), changes)
        return rows

    def counters(self):
        inventory = self.disk_inventory if os.name == "nt" else linux_disk_inventory()
        try:
            raw_disks = psutil.disk_io_counters(perdisk=True, nowrap=False) or {}
            disk = {
                physical_disk_id(name): value
                for name, value in raw_disks.items()
                if os.name == "nt" or name in inventory
            }
            aggregate = psutil.disk_io_counters() if os.name == "nt" else None
        except (OSError, RuntimeError):
            disk, aggregate = {}, None
        try:
            net = (psutil.net_io_counters(pernic=True) or {}).get(self.interface)
        except (OSError, RuntimeError):
            net = None
        return disk, aggregate, net, inventory

    def publish_disk_snapshot(self, snapshot):
        # The caller holds disk_lock while attaching counters and replacing the snapshot.
        drives = [
            {**dict(drive, totals=None, hourly_write=None, hourly_partial=False),
             **self.disk_readings.get(drive["name"], {})}
            for drive in snapshot["drives"]
        ]
        self.snapshot = dict(snapshot, drives=drives)

    def reset_disk_hour(self):
        with self.disk_lock:
            if self.snapshot is None:
                return False
            disk, _, _, _ = self.counters()
            if not disk:
                return False
            self.disk_readings = self.disk_measurements.update(disk, time.monotonic(), reset_hour=True)
            self.publish_disk_snapshot(self.snapshot)
            return True

    def collect(self):
        psutil.cpu_percent()
        psutil.cpu_percent(percpu=True)
        with self.disk_lock:
            previous_disk, previous_aggregate, previous_net, _ = self.counters()
            previous_time = time.monotonic()
            self.disk_readings = self.disk_measurements.update(previous_disk, previous_time)
        self.processes(0)
        interval = 2
        while True:
            time.sleep(max(0, previous_time + interval - time.monotonic()))
            now = time.monotonic()
            seconds = now - previous_time
            with self.disk_lock:
                disk, aggregate, net, inventory = self.counters()
                self.disk_readings = self.disk_measurements.update(disk, time.monotonic())
                sampled = time.time()
                boot = psutil.boot_time()
            memory = psutil.virtual_memory()
            drives = []
            disk_health = self.disk_health
            for name in sorted(inventory.keys() | disk.keys()):
                current = disk.get(name)
                drives.append(dict(
                    name=name, model=inventory.get(name),
                    rates=read_rates(current, previous_disk.get(name), seconds, ("read_bytes", "write_bytes")),
                    smart=disk_health.get(name),
                ))
            disk_rate = read_rates(aggregate, previous_aggregate, seconds, ("read_bytes", "write_bytes"))
            if os.name != "nt":
                rates = [drive["rates"] for drive in drives if drive["rates"] is not None]
                disk_rate = [sum(direction) for direction in zip(*rates)] if rates else None
            logical_loads = psutil.cpu_percent(percpu=True)
            physical = physical_loads(logical_loads, self.core_groups)
            adapters, cpu_temp, gpu_temps = self.windows_metrics
            sensor_bundle = collect_sensors(wmi_counters=self.windows_counters, gpus=self.gpus)
            merged_gpu_temps = {k: list(v) for k, v in gpu_temps.items()}
            for name, vals in (sensor_bundle.get("gpu_temperatures") or {}).items():
                merged_gpu_temps.setdefault(name, []).extend(vals)
            if cpu_temp is None:
                cpu_temp = sensor_bundle["cpu"].get("temperature")

            gpu_identifiers = self.gpu_identifiers
            if os.name == "nt":
                classified_gpus, igpu = windows_classify_gpus(
                    self.gpus, gpu_identifiers, adapters, merged_gpu_temps,
                    video_controllers=self.video_controllers, igpu_hint=self.igpu_model,
                )
            else:
                if cpu_temp is None:
                    cpu_temp = linux_cpu_temperature()
                classified_gpus, igpu = linux_detect_gpus(self.cpu_model, self.gpus)

            sensors_public = {k: v for k, v in sensor_bundle.items() if k != "gpu_temperatures"}
            snapshot = dict(
                host=self.host, uptime=max(0, int(sampled - boot)),
                sampled_at=int(sampled * 1000), cpu=psutil.cpu_percent(), cpu_model=self.cpu_model,
                cores=logical_loads, physical_cores=physical,
                core_threads=self.core_groups if physical is not None else None,
                cpu_temperature=cpu_temp,
                ram=dict(used=memory.total - memory.available, total=memory.total, percent=memory.percent),
                disk=disk_rate,
                drives=drives,
                network=read_rates(net, previous_net, seconds, ("bytes_recv", "bytes_sent")),
                interface=self.interface, processes=self.processes(seconds),
                process_disk_io=self.process_disk_io.rankings(),
                disk_process_io_by_drive=self.disk_process_trace.snapshot([drive["name"] for drive in drives], now),
                gpus=classified_gpus,
                igpu=igpu, gpu_processes=self.gpu_processes, volumes=self.volumes,
                sensors=sensors_public,
            )
            active_alerts, alert_history = self.alerts.evaluate(snapshot)
            snapshot["alerts"] = active_alerts
            snapshot["alert_config"] = self.alerts.get_config()
            snapshot["alert_history"] = alert_history
            self.history.record(snapshot)
            with self.disk_lock:
                self.publish_disk_snapshot(snapshot)
            previous_disk, previous_aggregate, previous_net, previous_time = disk, aggregate, net, now


class DashboardServer(ThreadingHTTPServer):
    terminal = None

    @property
    def scheme(self):
        return "https" if self.terminal else "http"

    def process_request_thread(self, request, client_address):
        if self.terminal:
            try:
                request.settimeout(5)
                request = self.terminal.settings.tls.wrap_socket(request, server_side=True)
            except OSError:
                self.shutdown_request(request)
                return
        super().process_request_thread(request, client_address)

    def server_close(self):
        if hasattr(self, "fleet") and self.fleet is not None:
            self.fleet.close()
        if hasattr(self, "monitor") and self.monitor is not None:
            self.monitor.close()
        if self.terminal:
            self.terminal.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *_):
        pass

    def send_body(self, status, content_type, body, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        style = "'self' 'unsafe-inline'" if self.server.terminal else "'self'"
        self.send_header("Content-Security-Policy",
                         f"default-src 'none'; script-src 'self'; style-src {style}; "
                         "img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, payload, headers=()):
        self.send_body(status, "application/json", json.dumps(payload).encode("utf-8"), headers=headers)

    def read_json_body(self, max_bytes=8192):
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > max_bytes:
            raise ValueError("Nieprawidłowy rozmiar żądania.")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def client_allowed(self):
        client = ipaddress.IPv4Address(self.client_address[0])
        host_header = (self.headers.get("Host") or "").casefold()
        return (client in self.server.network
                and (not self.server.viewers or client in self.server.viewers)
                and host_header in self.server.host_headers)

    def do_GET(self):
        parsed = urlsplit(self.path)
        static_path = parsed.path
        if not self.client_allowed():
            self.send_body(403, "text/plain", b"Forbidden")
        elif static_path.startswith("/api/terminal/"):
            handle_terminal(self)
        elif static_path in self.server.assets:
            content_type, body = self.server.assets[static_path]
            self.send_body(200, content_type, body)
        elif static_path == "/api/status":
            data = self.server.monitor.snapshot
            if data is None or time.time() * 1000 - data["sampled_at"] > 12000:
                self.send_json(503, {"error": "waiting for metrics"})
                return
            self.send_json(200, data)
        elif static_path == "/api/fleet":
            self.send_json(200, self.server.fleet.poll_all())
        elif static_path == "/api/history":
            params = parse_qs(parsed.query)
            try:
                window = int((params.get("window") or ["900"])[0])
            except ValueError:
                self.send_json(400, {"error": "invalid window"})
                return
            self.send_json(200, {"window": max(60, min(3600, window)), "samples": self.server.monitor.history.query(window)})
        elif static_path == "/api/export":
            params = parse_qs(parsed.query)
            fmt = (params.get("format") or ["json"])[0].lower()
            raw_window = (params.get("window") or ["3600"])[0]
            try:
                window = max(60, min(3600, int(raw_window)))
            except ValueError:
                self.send_body(400, "application/json", b'{"error":"invalid window"}')
                return
            stamp = time.strftime("%Y%m%d-%H%M%S")
            if fmt == "csv":
                body = self.server.monitor.history.export_csv(window)
                self.send_body(
                    200,
                    "text/csv; charset=utf-8",
                    body,
                    headers=[("Content-Disposition", f'attachment; filename="stan-pc-{stamp}.csv"')],
                )
            elif fmt == "json":
                body = self.server.monitor.history.export_json(window, host=self.server.monitor.host)
                self.send_body(
                    200,
                    "application/json; charset=utf-8",
                    body,
                    headers=[("Content-Disposition", f'attachment; filename="stan-pc-{stamp}.json"')],
                )
            else:
                self.send_body(400, "application/json", b'{"error":"invalid format"}')
        else:
            self.send_body(404, "text/plain", b"Not found")

    def do_POST(self):
        if self.path.startswith("/api/terminal/"):
            if self.client_allowed():
                handle_terminal(self, post=True)
            else:
                self.send_body(403, "text/plain", b"Forbidden")
            return
        # Cross-site forms cannot send this header. CORS preflights are not supported.
        origin = self.headers.get("Origin")
        same_origin = origin is None or origin == f"{self.server.scheme}://" + self.headers["Host"]
        action = self.headers.get("X-Stan-PC-Action")
        if not self.client_allowed() or not same_origin:
            self.send_body(403, "text/plain", b"Forbidden")
            return
        if self.path == "/api/disks/reset-hour":
            if action != "reset-hourly-write":
                self.send_body(403, "text/plain", b"Forbidden")
                return
            self.send_json(200, {"reset": True}) if self.server.monitor.reset_disk_hour() else self.send_json(503, {"error": "disk counters unavailable"})
            return
        if self.path == "/api/alerts/config":
            if action != "update-alerts":
                self.send_body(403, "text/plain", b"Forbidden")
                return
            try:
                updated = self.server.monitor.alerts.update_config(self.read_json_body())
            except (OSError, ValueError) as error:
                self.send_json(400, {"error": str(error)})
                return
            self.send_json(200, {"alerts": updated})
            return
        if self.path == "/api/fleet/hosts":
            if action != "update-fleet":
                self.send_body(403, "text/plain", b"Forbidden")
                return
            try:
                payload = self.read_json_body()
                if not isinstance(payload, dict):
                    raise ValueError("Oczekiwano obiektu JSON.")
                op = payload.get("action")
                if op == "add":
                    self.server.fleet.add_peer(payload.get("address", ""), port=int(payload.get("port") or PORT), label=str(payload.get("label") or ""))
                elif op == "remove":
                    self.server.fleet.remove_peer(str(payload.get("id") or ""))
                else:
                    raise ValueError("Nieznana operacja floty.")
            except (OSError, ValueError, TypeError) as error:
                self.send_json(400, {"error": str(error)})
                return
            self.send_json(200, self.server.fleet.poll_all(force=True))
            return
        if self.path == "/api/fleet/discover":
            if action != "discover-fleet":
                self.send_body(403, "text/plain", b"Forbidden")
                return
            self.send_json(200, {"discovered": self.server.fleet.discover_lan(port=self.server.server_port)})
            return
        self.send_body(404, "text/plain", b"Not found")


def _default_route_interface():
    try:
        for line in Path("/proc/net/route").read_text(encoding="utf-8", errors="replace").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 4 and parts[1] == "00000000" and (int(parts[3], 16) & 0x2):
                return parts[0]
    except (OSError, ValueError):
        pass
    return None


def select_primary_lan_ip(networks):
    lan = [(ip, iface) for ip, (iface, _) in networks.items() if not ip.is_loopback]
    if not lan:
        return None
    default_iface = _default_route_interface()
    if default_iface:
        for ip, iface in lan:
            if iface == default_iface:
                return ip
    virtual_prefixes = ("docker", "br-", "veth", "virbr", "podman", "cni", "flannel", "tailscale", "wg", "tun", "tap")
    physical = [ip for ip, iface in lan if not iface.lower().startswith(virtual_prefixes)]
    return physical[0] if physical else lan[0][0]


def argument_parser():
    parser = argparse.ArgumentParser(description="Stan PC — panel wydajności dla sieci lokalnej")
    parser.add_argument("--bind", type=ipaddress.IPv4Address, help="IPv4 karty sieciowej")
    parser.add_argument("--auto-bind", action="store_true", help="Automatycznie wybierz główną kartę LAN")
    parser.add_argument("--port", type=int, default=PORT, help=f"Port HTTP/HTTPS (domyślnie {PORT})")
    parser.add_argument("--config", type=Path, default=CONFIG, help="Ścieżka do konfiguracja.json")
    return parser


def configured_networks(args):
    try:
        configured_address, viewers, terminal = load_config(args.config)
    except (OSError, ValueError) as error:
        raise ValueError(f"Błąd w {args.config.name}: {error}") from error
    address = args.bind if args.bind is not None else configured_address
    loopback = ipaddress.IPv4Address("127.0.0.1")
    if address == loopback:
        networks = {loopback: ("Loopback" if os.name == "nt" else "lo", ipaddress.IPv4Network("127.0.0.0/8"))}
    else:
        try:
            networks = local_networks()
        except OSError as error:
            raise OSError(f"Nie można odczytać kart sieciowych: {error}") from error
    if address is not None and address not in networks:
        raise ValueError(f"Adres {address} nie należy do aktywnej karty tego komputera. Sprawdź host_ip w konfiguracji.")
    return address, viewers, networks, terminal


def create_server(address, viewers, networks, terminal=None, alert_config=None, config_path=CONFIG, port=PORT):
    interface, subnet = networks[address]
    invalid_viewers = sorted(ip for ip in viewers if ip not in subnet)
    if invalid_viewers:
        raise ValueError("Adresy viewer_ips spoza podsieci: " + ", ".join(map(str, invalid_viewers)))

    assets = {route: (content_type, (ROOT / filename).read_bytes())
              for route, (filename, content_type) in ASSETS.items()}
    html_type, html = assets["/"]
    for marker, route in [
        (b"__APP_REVISION__", "/app.js"),
        (b"__LINKS_REVISION__", "/apu-links.js"),
        (b"__FLEET_REVISION__", "/fleet.js"),
        (b"__FLEET_CSS_REVISION__", "/fleet.css"),
    ]:
        revision = hashlib.sha256(assets[route][1]).hexdigest()[:16].encode("ascii")
        html = html.replace(marker, revision)
    assets["/"] = (html_type, html)
    resolved_alerts = load_alert_config(config_path) if alert_config is None else alert_config
    monitor = Monitor(interface, alert_config=resolved_alerts)
    try:
        server = DashboardServer((str(address), port), Handler)
    except OSError as error:
        raise OSError(f"Nie można uruchomić panelu na {address}:{port}. {error}") from error
    server.network = subnet
    server.viewers = viewers | {address} if viewers else viewers
    host_name = (monitor.host or "").strip().casefold()
    allowed_hosts = {f"{address}:{port}".casefold()}
    if host_name:
        allowed_hosts.add(f"{host_name}:{port}")
        allowed_hosts.add(f"{host_name}.local:{port}")
    server.host_headers = allowed_hosts
    server.assets = assets
    server.monitor = monitor
    if terminal:
        server.terminal = TerminalSessions(terminal)
    server.fleet = FleetManager(
        address, port, subnet, monitor, config_path,
        initial_peers=load_fleet_config(config_path),
        local_scheme_fn=lambda: server.scheme,
    )
    return server


def main():
    parser = argument_parser()
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Port musi być liczbą z zakresu 1–65535.")
    try:
        address, viewers, networks, terminal = configured_networks(args)
    except ValueError as error:
        parser.error(str(error))
    except OSError as error:
        parser.exit(1, f"{error}\n")
    lan = [ip for ip in networks if not ip.is_loopback]
    if address is None:
        if len(lan) == 1:
            address = lan[0]
        elif lan and args.auto_bind:
            address = select_primary_lan_ip(networks)
        elif lan:
            if os.name == "posix" and not os.isatty(0):
                parser.error("Wykryto kilka adresów IPv4. Podaj --bind albo ustaw host_ip w konfiguracji.")
            print("Wybierz kartę sieciową komputera do monitorowania:")
            for index, option in enumerate(lan, 1):
                print(f"  {index}. {option}")
            while address is None:
                choice = input("Numer karty: ").strip()
                if choice.isdecimal() and len(choice) <= len(str(len(lan))) and 1 <= int(choice) <= len(lan):
                    address = lan[int(choice) - 1]
        else:
            parser.error("Nie znaleziono lokalnego adresu IPv4. Użyj --bind 127.0.0.1 do testu.")
    try:
        server = create_server(address, viewers, networks, terminal, config_path=args.config, port=args.port)
    except ValueError as error:
        parser.error(str(error))
    except OSError as error:
        parser.exit(1, f"{error}\n")
    with server:
        def stop(_signum, _frame):
            raise KeyboardInterrupt

        try:
            if os.name == "posix":
                signal.signal(signal.SIGTERM, stop)
            server.monitor.start()
            print(f"Adres panelu: {server.scheme}://{address}:{args.port}/", flush=True)
            if viewers:
                print("Dozwolone adresy odbiorców: " + ", ".join(map(str, sorted(viewers))), flush=True)
            print("Zatrzymanie: Ctrl+C", flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
