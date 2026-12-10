"""Zero-dependency Linux /proc & /sys fallback for the psutil subset used by Stan PC."""
from collections import namedtuple
try:
    import fcntl
except ImportError:
    fcntl = None
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import threading
import time

_IfStats = namedtuple("snicstats", "isup")
_IfAddr = namedtuple("snicaddr", "family address netmask")
_VMem = namedtuple("svmem", "total available percent")
_DiskIO = namedtuple("sdiskio", "read_bytes write_bytes")
_NetIO = namedtuple("snetio", "bytes_recv bytes_sent")
_Part = namedtuple("sdiskpart", "device mountpoint fstype")
_Usage = namedtuple("sdiskusage", "total used free percent")
_CpuTimes = namedtuple("pcputimes", "user system")
_MemInfo = namedtuple("pmem", "rss")
_ProcIO = namedtuple("pio", "read_bytes write_bytes")
_CpuFreq = namedtuple("scpufreq", "current")

_SIOCGIFADDR = 0x8915
_SIOCGIFNETMASK = 0x891B
_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
_PAGE_SIZE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096
_PSEUDO_FS = frozenset({
    "autofs", "bpf", "cgroup", "cgroup2", "configfs", "debugfs", "devpts", "devtmpfs",
    "efivarfs", "fusectl", "hugetlbfs", "mqueue", "nsfs", "overlay", "proc", "pstore",
    "ramfs", "rpc_pipefs", "securityfs", "selinuxfs", "squashfs", "sysfs", "tmpfs", "tracefs",
})
_IP_ADDR_RE = re.compile(r"^\d+:\s+([^\s:@]+)(?:@[^\s:]+)?\s+inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)")
_CPU_LOCK = threading.Lock()
_PREV_TOTAL = None
_PREV_PERCPU = None
_BOOT_TIME = None


def _read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _prefix_to_netmask(prefix):
    bits = max(0, min(32, int(prefix)))
    mask = (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF if bits else 0
    return socket.inet_ntoa(struct.pack("!I", mask))


def cpu_count():
    return os.cpu_count() or 1


def boot_time():
    global _BOOT_TIME
    if _BOOT_TIME is None:
        for line in _read_text("/proc/stat").splitlines():
            if line.startswith("btime "):
                try:
                    _BOOT_TIME = float(line.split()[1])
                    break
                except (IndexError, ValueError):
                    pass
    return _BOOT_TIME if _BOOT_TIME is not None else time.time()


def _parse_proc_stat():
    total, percpu = None, []
    for line in _read_text("/proc/stat").splitlines():
        if not line.startswith("cpu"):
            if total is not None:
                break
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            vals = [int(x) for x in parts[1:]]
        except ValueError:
            continue
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        tot = sum(vals)
        if parts[0] == "cpu":
            total = (tot, idle)
        elif parts[0][3:].isdecimal():
            percpu.append((tot, idle))
    return total, percpu


def _pct(prev, curr):
    if prev is None or curr is None:
        return 0.0
    dt = curr[0] - prev[0]
    di = curr[1] - prev[1]
    if dt <= 0:
        return 0.0
    return round(max(0.0, min(100.0, (dt - max(0, di)) * 100.0 / dt)), 1)


def cpu_percent(percpu=False):
    global _PREV_TOTAL, _PREV_PERCPU
    total, cpus = _parse_proc_stat()
    with _CPU_LOCK:
        if percpu:
            prev = _PREV_PERCPU
            _PREV_PERCPU = cpus
            if not prev or len(prev) != len(cpus):
                return [0.0] * len(cpus)
            return [_pct(p, c) for p, c in zip(prev, cpus)]
        prev = _PREV_TOTAL
        _PREV_TOTAL = total
        return _pct(prev, total)


def cpu_freq():
    for candidate in (
        "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq",
        "/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_cur_freq",
    ):
        raw = _read_text(candidate).strip()
        if raw.isdecimal():
            return _CpuFreq(round(int(raw) / 1000.0, 1))
    for line in _read_text("/proc/cpuinfo").splitlines():
        if line.lower().startswith("cpu mhz"):
            _, _, val = line.partition(":")
            try:
                return _CpuFreq(round(float(val.strip()), 1))
            except ValueError:
                pass
    return None


def virtual_memory():
    info = {}
    for line in _read_text("/proc/meminfo").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdecimal():
            info[key] = int(parts[0]) * 1024
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable")
    if avail is None:
        avail = info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0)
    avail = min(total, max(0, avail))
    pct = round((total - avail) * 100.0 / total, 1) if total > 0 else 0.0
    return _VMem(total=total, available=avail, percent=pct)


def net_if_stats():
    stats = {}
    root = Path("/sys/class/net")
    if not root.is_dir():
        return stats
    for entry in root.iterdir():
        flags_raw = _read_text(entry / "flags").strip()
        state = _read_text(entry / "operstate").strip().lower()
        isup = state in ("up", "unknown")
        if flags_raw:
            try:
                isup = bool(int(flags_raw, 0) & 0x1) and state != "down"
            except ValueError:
                pass
        stats[entry.name] = _IfStats(isup=isup)
    return stats


def net_if_addrs():
    addrs = {}
    try:
        proc = subprocess.run(
            ["ip", "-o", "-4", "addr", "show"],
            capture_output=True, text=True, errors="replace", timeout=3, check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            for line in proc.stdout.splitlines():
                m = _IP_ADDR_RE.match(line.strip())
                if m:
                    iface, ip_str, prefix = m.group(1), m.group(2), m.group(3)
                    addrs.setdefault(iface, []).append(
                        _IfAddr(socket.AF_INET, ip_str, _prefix_to_netmask(prefix))
                    )
            if addrs:
                return addrs
    except OSError:
        pass

    root = Path("/sys/class/net")
    if not root.is_dir() or fcntl is None:
        return addrs
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for entry in root.iterdir():
            name = entry.name
            if len(name) > 15:
                continue
            ifreq = struct.pack("256s", name.encode("ascii", "ignore")[:15])
            try:
                ip_bytes = fcntl.ioctl(sock.fileno(), _SIOCGIFADDR, ifreq)[20:24]
                mask_bytes = fcntl.ioctl(sock.fileno(), _SIOCGIFNETMASK, ifreq)[20:24]
            except OSError:
                continue
            addrs.setdefault(name, []).append(
                _IfAddr(socket.AF_INET, socket.inet_ntoa(ip_bytes), socket.inet_ntoa(mask_bytes))
            )
    finally:
        sock.close()
    return addrs


def net_io_counters(pernic=True):
    counters = {}
    for line in _read_text("/proc/net/dev").splitlines()[2:]:
        iface, sep, rest = line.partition(":")
        if not sep:
            continue
        fields = rest.split()
        if len(fields) >= 9:
            try:
                counters[iface.strip()] = _NetIO(bytes_recv=int(fields[0]), bytes_sent=int(fields[8]))
            except ValueError:
                pass
    if pernic:
        return counters
    return _NetIO(
        bytes_recv=sum(c.bytes_recv for c in counters.values()),
        bytes_sent=sum(c.bytes_sent for c in counters.values()),
    )


def disk_io_counters(perdisk=True, nowrap=False):
    counters = {}
    for line in _read_text("/proc/diskstats").splitlines():
        parts = line.split()
        if len(parts) < 10:
            continue
        try:
            counters[parts[2]] = _DiskIO(read_bytes=int(parts[5]) * 512, write_bytes=int(parts[9]) * 512)
        except ValueError:
            continue
    if perdisk:
        return counters
    return _DiskIO(
        read_bytes=sum(c.read_bytes for c in counters.values()),
        write_bytes=sum(c.write_bytes for c in counters.values()),
    )


def disk_partitions():
    by_device = {}
    for line in _read_text("/proc/mounts").splitlines():
        cols = line.split()
        if len(cols) < 3:
            continue
        device, mount, fstype = cols[0], cols[1].replace("\\040", " "), cols[2]
        if fstype in _PSEUDO_FS or mount.startswith(("/proc", "/sys", "/dev", "/run")):
            continue
        if not device.startswith("/") and fstype not in ("nfs", "nfs4", "cifs", "smb3"):
            continue
        prev = by_device.get(device)
        if prev is None or len(mount) < len(prev.mountpoint):
            by_device[device] = _Part(device=device, mountpoint=mount, fstype=fstype)
    return list(by_device.values())


def disk_usage(path):
    st = os.statvfs(path)
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    used = max(0, (st.f_blocks - st.f_bfree) * st.f_frsize)
    pct = round(used * 100.0 / total, 1) if total > 0 else 0.0
    return _Usage(total=total, used=used, free=free, percent=pct)


class Process:
    def __init__(self, info):
        self.info = info

    def io_counters(self):
        return self.info.get("io_counters")


def _read_process(pid_str, btime):
    base = Path("/proc") / pid_str
    stat_text = _read_text(base / "stat")
    if not stat_text:
        return None
    rparen = stat_text.rfind(")")
    lparen = stat_text.find("(")
    if lparen < 0 or rparen <= lparen:
        return None
    name = stat_text[lparen + 1:rparen]
    rest = stat_text[rparen + 2:].split()
    if len(rest) < 22:
        return None
    try:
        utime = int(rest[11]) / _CLK_TCK
        stime = int(rest[12]) / _CLK_TCK
        starttime = int(rest[19]) / _CLK_TCK
        rss_pages = int(rest[21])
    except ValueError:
        return None

    comm = _read_text(base / "comm").strip()
    if comm:
        name = comm

    io_obj = None
    io_text = _read_text(base / "io")
    if io_text:
        rb = wb = None
        for line in io_text.splitlines():
            try:
                if line.startswith("read_bytes:"):
                    rb = int(line.split(":", 1)[1].strip())
                elif line.startswith("write_bytes:"):
                    wb = int(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        if rb is not None and wb is not None:
            io_obj = _ProcIO(read_bytes=rb, write_bytes=wb)

    return Process({
        "pid": int(pid_str),
        "name": name,
        "create_time": btime + starttime,
        "cpu_times": _CpuTimes(user=utime, system=stime),
        "memory_info": _MemInfo(rss=max(0, rss_pages) * _PAGE_SIZE),
        "io_counters": io_obj,
    })


def process_iter(attrs=None):
    btime = boot_time()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return
    for entry in entries:
        if entry.isdecimal():
            proc = _read_process(entry, btime)
            if proc is not None:
                yield proc


process_iter.cache_clear = lambda: None
