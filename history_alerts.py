"""Server-side metric history ring buffer, export (CSV/JSON), and threshold alert engine."""
import csv
import io
import json
import threading
import time
from collections import deque

DEFAULT_ALERT_CONFIG = {
    "cpu_temp_warn": 85, "cpu_temp_crit": 95,
    "gpu_temp_warn": 85, "gpu_temp_crit": 95,
    "ram_percent_warn": 90, "volume_percent_warn": 90,
    "disk_temp_warn": 60, "disk_health": True,
}
NUMERIC_ALERT_BOUNDS = {
    "cpu_temp_warn": (30, 120), "cpu_temp_crit": (35, 130),
    "gpu_temp_warn": (30, 120), "gpu_temp_crit": (35, 130),
    "ram_percent_warn": (50, 99), "volume_percent_warn": (50, 99),
    "disk_temp_warn": (30, 100),
}
CSV_COLUMNS = (
    "sampled_at", "iso_time", "cpu", "cpu_temp", "igpu",
    "gpu", "gpu_temp", "ram", "download", "upload", "disk_read", "disk_write",
)
_SAMPLE_FIELDS = CSV_COLUMNS[2:]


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
    for key, val in data.items():
        if key == "disk_health":
            if not isinstance(val, bool):
                raise ValueError("alerts.disk_health musi być wartością logiczną (true/false).")
            merged[key] = val
            continue
        low, high = NUMERIC_ALERT_BOUNDS[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not (low <= val <= high):
            raise ValueError(f"alerts.{key} musi być liczbą z zakresu {low}–{high}.")
        merged[key] = round(float(val), 1) if isinstance(val, float) and not val.is_integer() else int(val)
    for prefix in ("cpu", "gpu"):
        if merged[f"{prefix}_temp_crit"] <= merged[f"{prefix}_temp_warn"]:
            merged[f"{prefix}_temp_crit"] = min(130, merged[f"{prefix}_temp_warn"] + 5)
    return merged


class MetricHistory:
    """Thread-safe ring buffer retaining up to 1 hour of 2-second metric snapshots."""

    def __init__(self, max_seconds=3600):
        self.max_seconds = max_seconds
        self._lock = threading.Lock()
        self._samples = deque()

    def record(self, snapshot):
        gpu = (snapshot.get("gpus") or [None])[0]
        net = snapshot.get("network") or (None, None)
        disk = snapshot.get("disk") or (None, None)
        point = {
            "t": snapshot["sampled_at"], "cpu": snapshot.get("cpu"),
            "cpu_temp": snapshot.get("cpu_temperature"),
            "igpu": (snapshot.get("igpu") or {}).get("usage"),
            "gpu": gpu.get("usage") if gpu else None,
            "gpu_temp": gpu.get("temperature") if gpu else None,
            "ram": (snapshot.get("ram") or {}).get("percent"),
            "download": net[0] if len(net) > 0 else None, "upload": net[1] if len(net) > 1 else None,
            "disk_read": disk[0] if len(disk) > 0 else None, "disk_write": disk[1] if len(disk) > 1 else None,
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
            cutoff = self._samples[-1]["t"] - window * 1000
            sliced = [item for item in self._samples if item["t"] >= cutoff]
        if max_points and len(sliced) > max_points:
            reduced = sliced[::max(1, len(sliced) // max_points)]
            if reduced[-1]["t"] != sliced[-1]["t"]:
                reduced.append(sliced[-1])
            return reduced
        return sliced

    def export_json(self, window_seconds=3600, host=""):
        samples = self.query(window_seconds, max_points=0)
        payload = {"host": host, "window_seconds": max(60, min(self.max_seconds, int(window_seconds))), "count": len(samples), "samples": samples}
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")

    def export_csv(self, window_seconds=3600):
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(CSV_COLUMNS)
        for item in self.query(window_seconds, max_points=0):
            iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(item["t"] / 1000))
            writer.writerow([item["t"], iso, *(item[f] for f in _SAMPLE_FIELDS)])
        return buf.getvalue().encode("utf-8")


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
            cfg, detected = dict(self._config), {}

            def check_temp(aid, label, temp, warn, crit):
                if not isinstance(temp, (int, float)):
                    return
                if temp >= crit:
                    detected[aid] = ("critical", f"Krytyczna temp. {label}", f"{temp:.1f} °C (próg {crit} °C)")
                elif temp >= warn:
                    detected[aid] = ("warning", f"Wysoka temp. {label}", f"{temp:.1f} °C (próg {warn} °C)")

            check_temp("cpu-temp", "CPU", snapshot.get("cpu_temperature"), cfg["cpu_temp_warn"], cfg["cpu_temp_crit"])
            for idx, gpu in enumerate(snapshot.get("gpus") or ()):
                check_temp(f"gpu-temp-{idx}", gpu.get("name") or f"GPU {idx + 1}", gpu.get("temperature"), cfg["gpu_temp_warn"], cfg["gpu_temp_crit"])

            ram_pct = (snapshot.get("ram") or {}).get("percent")
            if isinstance(ram_pct, (int, float)) and ram_pct >= cfg["ram_percent_warn"]:
                detected["ram-usage"] = ("critical" if ram_pct >= 96 else "warning", "Wysokie użycie RAM", f"{ram_pct:.1f}% (próg {cfg['ram_percent_warn']}%)")

            for vol in snapshot.get("volumes") or ():
                total = vol.get("total") or 0
                if total > 0:
                    pct = 100.0 * (vol.get("used") or 0) / total
                    if pct >= cfg["volume_percent_warn"]:
                        name = vol.get("name") or "wolumin"
                        detected[f"vol-{name}"] = ("critical" if pct >= 96 else "warning", f"Mało miejsca: {name}", f"{pct:.1f}% zajęte (próg {cfg['volume_percent_warn']}%)")

            for drv in snapshot.get("drives") or ():
                smart = drv.get("smart") or {}
                label = drv.get("model") or drv.get("name") or "Dysk"
                temp = smart.get("temperature")
                if isinstance(temp, (int, float)) and temp >= cfg["disk_temp_warn"]:
                    detected[f"disk-temp-{drv.get('name')}"] = ("warning", f"Wysoka temp. dysku: {label}", f"{temp:.0f} °C (próg {cfg['disk_temp_warn']} °C)")
                health = (smart.get("health") or "").strip()
                if cfg["disk_health"] and health and health.casefold() not in {"healthy", "ok"}:
                    detected[f"disk-health-{drv.get('name')}"] = ("critical", f"Ostrzeżenie SMART: {label}", f"Status: {health}")

            active_list = []
            for aid, (level, title, detail) in detected.items():
                prev = self._active.get(aid)
                entry = {"id": aid, "level": level, "title": title, "detail": detail, "since": prev["since"] if prev else now}
                active_list.append(entry)
                if prev is None or prev["level"] != level:
                    self._history.appendleft({"time": now, "level": level, "title": title, "detail": detail})
                self._active[aid] = entry
            for expired in set(self._active) - set(detected):
                del self._active[expired]

            active_list.sort(key=lambda item: (0 if item["level"] == "critical" else 1, item["since"]))
            return active_list, list(self._history)
