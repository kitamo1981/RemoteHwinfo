"""Optional per-device process I/O collection, with no division of aggregate totals."""
import atexit
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading

from process_disk_io import ProcessDiskIO


LINUX_TRACE = r'''
BEGIN { printf("stan-pc-ready\n"); }
tracepoint:block:block_bio_queue /args.nr_sector && pid/
{
    $read = strcontains(args.rwbs, "R");
    if ($read || strcontains(args.rwbs, "W")) {
        $size = (uint64)args.nr_sector * 512;
        $leader = curtask->group_leader;
        if (@slot == 0) {
            @first[args.dev, pid, $leader->start_time, $leader->comm, $read] = sum($size);
        } else {
            @second[args.dev, pid, $leader->start_time, $leader->comm, $read] = sum($size);
        }
    }
}
interval:s:2 {
    // Print the inactive map because userspace reads it asynchronously.
    if (@slot == 0) {
        @slot = 1;
        print(@first);
        clear(@first);
    } else {
        @slot = 0;
        print(@second);
        clear(@second);
    }
}
END { clear(@first); clear(@second); clear(@slot); }
'''


def linux_devices(names, root=Path("/sys/block")):
    devices = {}
    for name in names:
        drive = root / name
        entries = [drive, *drive.glob("*")]
        for entry in entries:
            if entry != drive and not (entry / "partition").is_file():
                continue
            try:
                major, minor = (int(value) for value in (entry / "dev").read_text().split(":"))
            except (OSError, ValueError):
                continue
            devices[(major << 20) | minor] = name
    return devices


class DiskProcessTrace:
    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.pending = {}
        self.history = {}
        self.process = None
        self.etw = None
        self.status = "unavailable"
        self.reason = None
        self.windows = os.name == "nt"

    def _set_status(self, status, reason=None):
        with self.lock:
            self.status = status
            self.reason = reason

    def run(self):
        if self.windows:
            executable = self.root / "disk-trace" / "out" / "DiskTrace.exe"
            if executable.is_file():
                command = [str(executable)]
            else:
                from windows_etw import WindowsDiskETW

                self.etw = WindowsDiskETW(self.consume, self._set_status)
                atexit.register(self.stop)
                try:
                    self.etw.run()
                finally:
                    self.etw = None
                return
        else:
            executable = shutil.which("bpftrace")
            if not executable:
                self._set_status("unavailable", "missing_bpftrace")
                return
            command = [executable, "-q", "-B", "line", "-f", "json", "-e", LINUX_TRACE]

        try:
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  stdin=subprocess.PIPE, encoding="utf-8", errors="replace",
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
                self.process = process
                atexit.register(self.stop)
                for line in process.stdout:
                    try:
                        self.consume(json.loads(line))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
        except OSError:
            pass
        finally:
            self.process = None
            with self.lock:
                was_active = self.status == "active"
                self.status = "unavailable"
                if not was_active and self.reason is None:
                    self.reason = "needs_admin"

    def stop(self):
        etw = self.etw
        if etw is not None:
            etw.stop()
        process = self.process
        if process is not None and process.poll() is None:
            try:
                if self.windows:
                    process.stdin.close()
                else:
                    process.terminate()
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass

    def consume(self, message):
        if isinstance(message, dict):
            if message.get("ready") or (message.get("type") == "printf" and message.get("data") == "stan-pc-ready\n"):
                self.status = "active"
                return
            if message.get("type") != "map":
                return
            rows = []
            for map_name in ("@first", "@second"):
                for key, amount in message["data"].get(map_name, {}).items():
                    dev, pid, started, remainder = key.split(",", 3)
                    name, operation = remainder.rsplit(",", 1)
                    is_read = int(operation) == 1
                    rows.append(dict(disk=int(dev), pid=int(pid), start=int(started), name=name.strip(),
                                     read=amount if is_read else 0, write=0 if is_read else amount))
            if not rows:
                return
        else:
            rows = message

        with self.lock:
            self.status = "active"
            for row in rows:
                disk = row["disk"]
                key = (int(row["pid"]), int(row["start"]))
                self.add(self.pending.setdefault(disk, {}), key, row["name"], int(row["read"]), int(row["write"]))

    @staticmethod
    def add(changes, key, name, read, write):
        if read <= 0 and write <= 0:
            return
        _, old_read, old_write = changes.get(key, ("", 0, 0))
        changes[key] = (name, old_read + max(0, read), old_write + max(0, write))

    def snapshot(self, names, now):
        with self.lock:
            pending, self.pending = self.pending, {}
            status = self.status
            reason = self.reason
        changes = {}
        if pending:
            inventory = {name: name for name in names} if self.windows else linux_devices(names)
            for dev, processes in pending.items():
                disk = inventory.get(dev)
                if disk is not None:
                    disk_changes = changes.setdefault(disk, {})
                    for key, (name, read, write) in processes.items():
                        self.add(disk_changes, key, name, read, write)

        rankings = {}
        for disk in names:
            if status == "active" or disk in self.history:
                history = self.history.setdefault(disk, ProcessDiskIO())
                history.update(now, changes.get(disk, {}))
                rankings[disk] = history.rankings()
        return dict(active=status == "active", reason=reason, drives=rankings)
