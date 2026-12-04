"""Server-side metric history ring buffer, export (CSV/JSON), and threshold alert engine."""
import csv
import io
import json
import threading
import time
from collections import deque

DEFAULT_ALERT_CONFIG = {
    "cpu_temp_warn": 85,
    "cpu_temp_crit": 95,
    "gpu_temp_warn": 85,
    "gpu_temp_crit": 95,
    "ram_percent_warn": 90,
    "volume_percent_warn": 90,
    "disk_temp_warn": 60,
    "disk_health": True,
}

NUMERIC_ALERT_BOUNDS = {
    "cpu_temp_warn": (30, 120),
    "cpu_temp_crit": (35, 130),
    "gpu_temp_warn": (30, 120),
    "gpu_temp_crit": (35, 130),
    "ram_percent_warn": (50, 99),
    "volume_percent_warn": (50, 99),
    "disk_temp_warn": (30, 100),
}

CSV_COLUMNS = (
    "sampled_at",
    "iso_time",
    "cpu",
    "cpu_temp",
    "igpu",
    "gpu",
    "gpu_temp",
    "ram",
    "download",
    "upload",
    "disk_read",
    "disk_write",
)


def validate_alert_config(data, base=None):
    """Validate and merge optional alert threshold configuration."""
    merged = dict(DEFAULT_ALERT_CONFIG if base is None else base)
    if data is None:
        return merged
    if not isinstance(data, dict):
        raise ValueError("Pole alerts musi być obiektem JSON.")
    unknown = set(data) - set(DEFAULT_ALERT_CONFIG)
    if unknown:
        raise ValueError("Nieznane pola w alerts: " + ", ".join(sorted(unknown)))
    for key, value in data.items():
        if key == "disk_health":
            if not isinstance(value, bool):
                raise ValueError("alerts.disk_health musi być wartością logiczną (true/false).")
            merged[key] = value
            continue
        low, high = NUMERIC_ALERT_BOUNDS[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not (low <= value <= high):
            raise ValueError(f"alerts.{key} musi być liczbą z zakresu {low}–{high}.")
        merged[key] = round(float(value), 1) if isinstance(value, float) and not value.is_integer() else int(value)
    if merged["cpu_temp_crit"] <= merged["cpu_temp_warn"]:
        merged["cpu_temp_crit"] = min(130, merged["cpu_temp_warn"] + 5)
    if merged["gpu_temp_crit"] <= merged["gpu_temp_warn"]:
        merged["gpu_temp_crit"] = min(130, merged["gpu_temp_warn"] + 5)
    return merged


class MetricHistory:
    """Thread-safe ring buffer retaining up to 1 hour of 2-second metric snapshots."""

    def __init__(self, max_seconds=3600):
        self.max_seconds = max_seconds
        self._lock = threading.Lock()
        self._samples = deque()

    def record(self, snapshot):
        gpus = snapshot.get("gpus") or []
        primary_gpu = gpus[0] if gpus else None
        net = snapshot.get("network") or (None, None)
        disk = snapshot.get("disk") or (None, None)
        point = {
            "t": snapshot["sampled_at"],
            "cpu": snapshot.get("cpu"),
            "cpu_temp": snapshot.get("cpu_temperature"),
            "igpu": (snapshot.get("igpu") or {}).get("usage"),
            "gpu": primary_gpu.get("usage") if primary_gpu else None,
            "gpu_temp": primary_gpu.get("temperature") if primary_gpu else None,
            "ram": (snapshot.get("ram") or {}).get("percent"),
            "download": net[0] if len(net) > 0 else None,
            "upload": net[1] if len(net) > 1 else None,
            "disk_read": disk[0] if len(disk) > 0 else None,
            "disk_write": disk[1] if len(disk) > 1 else None,
        }
        cutoff = point["t"] - self.max_seconds * 1000
        with self._lock:
            if self._samples and point["t"] < self._samples[-1]["t"]:
                self._samples.clear()
            self._samples.append(point)
            while self._samples and self._samples[0]["t"] < cutoff:
                self._samples.popleft()

    def query(self, window_seconds=900, max_points=360):
        window = max(60, min(self.max_seconds, int(window_seconds)))
        with self._lock:
            if not self._samples:
                return []
            latest = self._samples[-1]["t"]
            cutoff = latest - window * 1000
            sliced = [item for item in self._samples if item["t"] >= cutoff]

        if max_points and len(sliced) > max_points:
            step = max(1, len(sliced) // max_points)
            reduced = sliced[::step]
            if reduced[-1]["t"] != sliced[-1]["t"]:
                reduced.append(sliced[-1])
            return reduced
        return sliced

    def export_json(self, window_seconds=3600, host=""):
        samples = self.query(window_seconds, max_points=0)
        payload = {
            "host": host,
            "window_seconds": max(60, min(self.max_seconds, int(window_seconds))),
            "count": len(samples),
            "samples": samples,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")

    def export_csv(self, window_seconds=3600):
        samples = self.query(window_seconds, max_points=0)
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(CSV_COLUMNS)
        for item in samples:
            iso_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(item["t"] / 1000))
            writer.writerow(
                [
                    item["t"],
                    iso_time,
                    item["cpu"],
                    item["cpu_temp"],
                    item["igpu"],
                    item["gpu"],
                    item["gpu_temp"],
                    item["ram"],
                    item["download"],
                    item["upload"],
                    item["disk_read"],
                    item["disk_write"],
                ]
            )
        return buffer.getvalue().encode("utf-8")


class AlertEngine:
    """Evaluates live snapshots against configurable warning/critical thresholds."""

    def __init__(self, config=None):
        self._lock = threading.Lock()
        self._config = validate_alert_config(config)
        self._active = {}
        self._history = deque(maxlen=50)

    def get_config(self):
        with self._lock:
            return dict(self._config)

    def update_config(self, patch):
        with self._lock:
            self._config = validate_alert_config(patch, base=self._config)
            return dict(self._config)

    def evaluate(self, snapshot):
        now = snapshot.get("sampled_at") or int(time.time() * 1000)
        with self._lock:
            cfg = dict(self._config)
            detected = {}

            cpu_temp = snapshot.get("cpu_temperature")
            if isinstance(cpu_temp, (int, float)):
                if cpu_temp >= cfg["cpu_temp_crit"]:
                    detected["cpu-temp"] = ("critical", "Krytyczna temp. CPU", f"{cpu_temp:.1f} °C (próg {cfg['cpu_temp_crit']} °C)")
                elif cpu_temp >= cfg["cpu_temp_warn"]:
                    detected["cpu-temp"] = ("warning", "Wysoka temp. CPU", f"{cpu_temp:.1f} °C (próg {cfg['cpu_temp_warn']} °C)")

            for idx, gpu in enumerate(snapshot.get("gpus") or []):
                temp = gpu.get("temperature")
                name = gpu.get("name") or f"GPU {idx + 1}"
                if isinstance(temp, (int, float)):
                    if temp >= cfg["gpu_temp_crit"]:
                        detected[f"gpu-temp-{idx}"] = ("critical", f"Krytyczna temp. {name}", f"{temp:.1f} °C (próg {cfg['gpu_temp_crit']} °C)")
                    elif temp >= cfg["gpu_temp_warn"]:
                        detected[f"gpu-temp-{idx}"] = ("warning", f"Wysoka temp. {name}", f"{temp:.1f} °C (próg {cfg['gpu_temp_warn']} °C)")

            ram_pct = (snapshot.get("ram") or {}).get("percent")
            if isinstance(ram_pct, (int, float)) and ram_pct >= cfg["ram_percent_warn"]:
                level = "critical" if ram_pct >= 96 else "warning"
                detected["ram-usage"] = (level, "Wysokie użycie RAM", f"{ram_pct:.1f}% (próg {cfg['ram_percent_warn']}%)")

            for volume in snapshot.get("volumes") or []:
                total = volume.get("total") or 0
                used = volume.get("used") or 0
                if total > 0:
                    pct = 100.0 * used / total
                    if pct >= cfg["volume_percent_warn"]:
                        vol_name = volume.get("name") or "wolumin"
                        level = "critical" if pct >= 96 else "warning"
                        detected[f"vol-{vol_name}"] = (level, f"Mało miejsca: {vol_name}", f"{pct:.1f}% zajęte (próg {cfg['volume_percent_warn']}%)")

            for drive in snapshot.get("drives") or []:
                smart = drive.get("smart") or {}
                label = drive.get("model") or drive.get("name") or "Dysk"
                temp = smart.get("temperature")
                if isinstance(temp, (int, float)) and temp >= cfg["disk_temp_warn"]:
                    detected[f"disk-temp-{drive.get('name')}"] = (
                        "warning",
                        f"Wysoka temp. dysku: {label}",
                        f"{temp:.0f} °C (próg {cfg['disk_temp_warn']} °C)",
                    )
                health = (smart.get("health") or "").strip()
                if cfg["disk_health"] and health and health.casefold() not in {"healthy", "ok"}:
                    detected[f"disk-health-{drive.get('name')}"] = (
                        "critical",
                        f"Ostrzeżenie SMART: {label}",
                        f"Status: {health}",
                    )

            active_list = []
            for alert_id, (level, title, detail) in detected.items():
                prev = self._active.get(alert_id)
                since = prev["since"] if prev else now
                entry = {"id": alert_id, "level": level, "title": title, "detail": detail, "since": since}
                active_list.append(entry)
                if prev is None or prev["level"] != level:
                    self._history.appendleft({"time": now, "level": level, "title": title, "detail": detail})
                self._active[alert_id] = entry

            for expired in set(self._active) - set(detected):
                del self._active[expired]

            active_list.sort(key=lambda item: (0 if item["level"] == "critical" else 1, item["since"]))
            return active_list, list(self._history)
