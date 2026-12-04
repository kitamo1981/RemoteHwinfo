"""Persistent PowerShell telemetry worker for low-overhead Windows metrics and SMART queries."""
import base64
import json
import os
import subprocess
import threading
import time
from pathlib import Path

SENTINEL = "@@STANPC_JSON@@"

WORKER_SCRIPT = r"""
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'

function Write-Payload($obj) {
    $json = ConvertTo-Json -InputObject $obj -Depth 4 -Compress
    [Console]::Out.WriteLine("@@STANPC_JSON@@" + $json)
    [Console]::Out.Flush()
}

function Get-MetricsPayload {
    $engines = $null
    $memory = $null
    $adapters = $null
    $sensors = @()
    $hardware = @()
    $source = $null
    try {
        $engines = @(Get-CimInstance Win32_PerfRawData_GPUPerformanceCounters_GPUEngine |
            Select-Object Name, RunningTime, Timestamp_Sys100NS)
    } catch {}
    try {
        $memory = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory |
            Select-Object Name, DedicatedUsage)
    } catch {}
    try {
        $adapters = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory |
            Select-Object Name, DedicatedUsage, SharedUsage)
    } catch {}
    foreach ($ns in @('root/LibreHardwareMonitor', 'root/OpenHardwareMonitor')) {
        try {
            $found = @(Get-CimInstance -Namespace $ns -ClassName Sensor `
                -Filter "SensorType='Temperature' OR SensorType='Clock' OR SensorType='Power' OR SensorType='Fan' OR SensorType='Voltage'" |
                Select-Object Name, Parent, SensorType, Value)
            if ($found.Count -gt 0) {
                $sensors = $found
                $hardware = @(Get-CimInstance -Namespace $ns -ClassName Hardware | Select-Object Name, Identifier)
                $source = if ($ns -like '*Libre*') { 'LibreHardwareMonitor' } else { 'OpenHardwareMonitor' }
                break
            }
        } catch {}
    }
    return @{
        engines = $engines
        memory = $memory
        adapters = $adapters
        sensors = $sensors
        hardware = $hardware
        sensor_source = $source
    }
}

function Get-InventoryPayload {
    $disks = @()
    $cards = @()
    $controllers = @()
    try {
        $disks = @(Get-CimInstance Win32_DiskDrive | Select-Object DeviceID, Model, Size, InterfaceType, MediaType, Status)
    } catch {}
    try {
        $cards = @(Get-PnpDevice -Class Display -PresentOnly | ForEach-Object {
            $id = Get-PnpDeviceProperty -InstanceId $_.InstanceId `
                -KeyName '{60B193CB-5276-4D0F-96FC-F173ABAD3EC6} 2' -ErrorAction SilentlyContinue
            [pscustomobject]@{
                name = $_.FriendlyName
                device = $_.InstanceId
                luid = $(if ($id -and $id.Data) { ([uint64]$id.Data).ToString('x16') })
            }
        })
    } catch {}
    try {
        $controllers = @(Get-CimInstance Win32_VideoController | ForEach-Object {
            [pscustomobject]@{
                name = $_.Name
                device = $_.PNPDeviceID
                vram_bytes = $_.AdapterRAM
            }
        })
    } catch {}
    return @{
        disks = $disks
        cards = $cards
        controllers = $controllers
    }
}

function Get-SmartPayload {
    $items = @()
    try {
        $phys = @(Get-PhysicalDisk)
        foreach ($d in $phys) {
            $rel = $null
            try { $rel = Get-StorageReliabilityCounter -PhysicalDisk $d -ErrorAction SilentlyContinue } catch {}
            $items += [pscustomobject]@{
                device_id = $d.DeviceId
                model = $d.FriendlyName
                health = if ($d.HealthStatus) { [string]$d.HealthStatus } else { $null }
                operational_status = if ($d.OperationalStatus) { [string]$d.OperationalStatus } else { $null }
                media_type = if ($d.MediaType) { [string]$d.MediaType } else { $null }
                bus_type = if ($d.BusType) { [string]$d.BusType } else { $null }
                size_bytes = $d.Size
                temperature = if ($rel -and $null -ne $rel.Temperature -and $rel.Temperature -gt 0) { [int]$rel.Temperature } else { $null }
                wear = if ($rel -and $null -ne $rel.Wear) { [int]$rel.Wear } else { $null }
                power_on_hours = if ($rel -and $null -ne $rel.PowerOnHours) { [int]$rel.PowerOnHours } else { $null }
                read_errors = if ($rel -and $null -ne $rel.ReadErrorsTotal) { [int64]$rel.ReadErrorsTotal } else { $null }
                write_errors = if ($rel -and $null -ne $rel.WriteErrorsTotal) { [int64]$rel.WriteErrorsTotal } else { $null }
            }
        }
    } catch {}
    return @{ smart = $items }
}

while ($true) {
    $cmd = [Console]::In.ReadLine()
    if ($null -eq $cmd -or $cmd -eq 'quit') { break }
    switch ($cmd.Trim()) {
        'metrics'   { Write-Payload (Get-MetricsPayload) }
        'inventory' { Write-Payload (Get-InventoryPayload) }
        'smart'     { Write-Payload (Get-SmartPayload) }
        default     { Write-Payload @{ error = 'unknown command' } }
    }
}
"""


def parse_smart_payload(payload):
    """Normalize Get-SmartPayload response keyed by PhysicalDriveN."""
    result = {}
    for item in (payload or {}).get("smart") or []:
        dev = item.get("device_id")
        if dev is None or str(dev).strip() == "":
            continue
        key = f"PhysicalDrive{str(dev).strip()}"
        result[key] = {
            "health": item.get("health"),
            "operational_status": item.get("operational_status"),
            "media_type": item.get("media_type"),
            "bus_type": item.get("bus_type"),
            "size_bytes": item.get("size_bytes"),
            "temperature": item.get("temperature"),
            "wear": item.get("wear"),
            "power_on_hours": item.get("power_on_hours"),
            "read_errors": item.get("read_errors"),
            "write_errors": item.get("write_errors"),
        }
    return result


class WindowsMetricsWorker:
    """Manages one persistent PowerShell process to avoid per-tick process spawn overhead."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._closed = False
        self._last_failure = 0.0

    def _powershell_path(self):
        return str(
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32/WindowsPowerShell/v1.0/powershell.exe"
        )

    def _start_locked(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        self._stop_locked()
        encoded = base64.b64encode(WORKER_SCRIPT.encode("utf-16-le")).decode("ascii")
        self._proc = subprocess.Popen(
            [self._powershell_path(), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8-sig",
            errors="replace",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _stop_locked(self):
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.write("quit\n")
                proc.stdin.flush()
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.kill()
        except OSError:
            pass

    def query(self, command, timeout=10.0):
        """Execute a named query ('metrics', 'inventory', 'smart') on the persistent worker."""
        if os.name != "nt" or self._closed:
            return None
        with self._lock:
            if self._closed:
                return None
            if time.monotonic() - self._last_failure < 2.0 and self._proc is None:
                return None
            try:
                self._start_locked()
                proc = self._proc
                proc.stdin.write(command + "\n")
                proc.stdin.flush()

                line_holder = []

                def _read():
                    while True:
                        line = proc.stdout.readline()
                        if not line:
                            break
                        if line.startswith(SENTINEL):
                            line_holder.append(line[len(SENTINEL):].strip())
                            break

                reader = threading.Thread(target=_read, daemon=True)
                reader.start()
                reader.join(timeout)
                if reader.is_alive() or not line_holder:
                    self._stop_locked()
                    self._last_failure = time.monotonic()
                    return None
                return json.loads(line_holder[0])
            except (OSError, ValueError, subprocess.SubprocessError):
                self._stop_locked()
                self._last_failure = time.monotonic()
                return None

    def close(self):
        with self._lock:
            self._closed = True
            self._stop_locked()
