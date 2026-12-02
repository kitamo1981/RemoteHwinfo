"""Calendar-day totals derived from physical disk counters."""
import json
import os
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path


class DailyDiskIO:
    def __init__(self, path=None):
        data_home = os.environ.get("LOCALAPPDATA")
        default_dir = Path(data_home) / "Stan-PC" if data_home else Path.home() / ".stan-pc"
        self.path = Path(path) if path is not None else default_dir / "dyski-dziennie.json"
        self.lock = threading.Lock()
        self.reset_day = None
        self.entries = self.load()
        self.saved_day = None
        self.last_save = None

    def load(self):
        try:
            records = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(records, dict):
                return {}
            self.reset_day = records.pop("_reset_day", None)
            return {key: record for key, record in records.items() if self.valid(record)}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def valid(record):
        return (
            isinstance(record, dict)
            and isinstance(record.get("day"), str)
            and all(type(record.get(key)) in (int, float) and 0 <= record[key] < 10**11
                    for key in ("sampled", "boot"))
            and all(isinstance(record.get(key), list) and len(record[key]) == 2
                    and all(type(value) is int and value >= 0 for value in record[key])
                    for key in ("raw", "daily"))
            and type(record.get("partial")) is bool
        )

    def update(self, counters, sampled, boot):
        local = datetime.fromtimestamp(sampled)
        day = local.date().isoformat()
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0).timestamp()
        boot_today = midnight <= boot <= sampled
        readings = {}
        with self.lock:
            self.entries = {key: record for key, record in self.entries.items()
                            if record["sampled"] >= sampled - 2 * 86400}
            for name, counter in counters.items():
                raw = [counter.read_bytes, counter.write_bytes]
                if min(raw) < 0:
                    continue
                previous = self.entries.get(name)
                if previous is None and self.reset_day == day:
                    daily, partial = [0, 0], True
                else:
                    daily, partial = self.sum_for_day(raw, previous, day, midnight, sampled, boot, boot_today)
                self.entries[name] = dict(day=day, sampled=sampled, boot=boot, raw=raw, daily=daily, partial=partial)
                readings[name] = (daily, partial)
            moment = time.monotonic()
            if readings and (self.saved_day != day or self.last_save is None or moment - self.last_save >= 300):
                self.saved_day, self.last_save = day, moment
                self.write()
        return day, readings

    def reset(self, counters, sampled, boot):
        day = datetime.fromtimestamp(sampled).date().isoformat()
        entries = {
            name: dict(day=day, sampled=sampled, boot=boot, daily=[0, 0], partial=True,
                       raw=[counter.read_bytes, counter.write_bytes])
            for name, counter in counters.items()
        }
        with self.lock:
            previous_entries, previous_reset_day = self.entries, self.reset_day
            self.entries, self.reset_day = entries, day
            if not self.write():
                self.entries, self.reset_day = previous_entries, previous_reset_day
                raise OSError("Nie udało się zapisać ustawienia liczników dziennych.")
            self.saved_day, self.last_save = day, time.monotonic()
        return day, {name: (record["daily"], record["partial"]) for name, record in entries.items()}

    @staticmethod
    def sum_for_day(raw, previous, day, midnight, sampled, boot, boot_today):
        if previous is not None and previous["sampled"] <= sampled:
            same_boot = abs(previous["boot"] - boot) < 5
            delta = [current - before for current, before in zip(raw, previous["raw"])]
            if previous["day"] == day:
                if not same_boot:
                    added = raw if boot_today and boot >= previous["sampled"] else [0, 0]
                    partial = True
                else:
                    added = [change if change >= 0 else current for change, current in zip(delta, raw)]
                    partial = previous["partial"] or min(delta) < 0
                return [total + change for total, change in zip(previous["daily"], added)], partial
            elapsed = sampled - previous["sampled"]
            if same_boot and min(delta) >= 0 and previous["sampled"] < midnight <= sampled and elapsed <= 10:
                share = (sampled - midnight) / elapsed
                return [round(change * share) for change in delta], False
        return (raw if boot_today else [0, 0]), sampled - midnight > 10

    def flush(self):
        with self.lock:
            if self.last_save is not None:
                self.write()

    def write(self):
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             delete=False, suffix=".tmp") as stream:
                temporary = Path(stream.name)
                json.dump(dict(self.entries, _reset_day=self.reset_day), stream,
                          separators=(",", ":"), allow_nan=False)
            os.replace(temporary, self.path)
            return True
        except OSError:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
            return False
