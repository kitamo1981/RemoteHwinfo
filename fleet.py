"""Multi-PC fleet aggregation, validation, and LAN discovery for Stan PC."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
from pathlib import Path

DEFAULT_PORT = 8780
LAN_RANGES = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
MAX_PEERS = 24
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
SPARKLINE_LEN = 42


def is_allowed_lan_ip(ip_obj):
    return isinstance(ip_obj, ipaddress.IPv4Address) and (
        ip_obj.is_loopback or any(ip_obj in net for net in LAN_RANGES)
    )


def parse_peer_spec(entry):
    """Validate a single fleet peer entry (string 'ip[:port]' or dict)."""
    label = ""
    port = DEFAULT_PORT
    if isinstance(entry, str):
        raw = entry.strip()
        if not raw:
            raise ValueError("Adres hosta we flocie nie może być pusty.")
        if ":" in raw:
            host_part, port_part = raw.rsplit(":", 1)
            if not port_part.isdecimal():
                raise ValueError(f"Nieprawidłowy port hosta: {raw}")
            port = int(port_part)
        else:
            host_part = raw
        address_str = host_part.strip()
    elif isinstance(entry, dict):
        allowed_keys = {"id", "address", "port", "label"}
        extra = set(entry) - allowed_keys
        if extra:
            raise ValueError("Nieznane pola wpisu floty: " + ", ".join(sorted(extra)))
        address_str = str(entry.get("address") or "").strip()
        if "port" in entry and entry["port"] is not None:
            raw_port = entry["port"]
            if isinstance(raw_port, bool) or not isinstance(raw_port, int):
                raise ValueError("Port hosta we flocie musi być liczbą całkowitą.")
            port = raw_port
        if "label" in entry and entry["label"] is not None:
            if not isinstance(entry["label"], str):
                raise ValueError("Etykieta hosta we flocie musi być tekstem.")
            label = entry["label"].strip()[:48]
    else:
        raise ValueError("Każdy wpis w polu fleet musi być adresem IPv4 lub obiektem.")

    try:
        ip_obj = ipaddress.IPv4Address(address_str)
    except ValueError as error:
        raise ValueError(f"Nieprawidłowy adres IPv4 we flocie: {address_str!r}") from error

    if not is_allowed_lan_ip(ip_obj):
        raise ValueError(f"Adres {ip_obj} spoza sieci lokalnej (LAN) nie jest dozwolony.")
    if not (1 <= port <= 65535):
        raise ValueError(f"Port {port} poza zakresem 1-65535.")

    ip_text = str(ip_obj)
    peer = {"id": f"{ip_text}:{port}", "address": ip_text, "port": port}
    if label:
        peer["label"] = label
    return peer


def validate_fleet_config(raw):
    """Validate optional 'fleet' list from konfiguracja.json."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("Pole fleet musi być listą komputerów.")
    peers = []
    seen = set()
    for item in raw:
        peer = parse_peer_spec(item)
        if peer["id"] in seen:
            continue
        seen.add(peer["id"])
        peers.append(peer)
        if len(peers) > MAX_PEERS:
            raise ValueError(f"Maksymalna liczba komputerów we flocie to {MAX_PEERS}.")
    return peers


def _num(value, digits=1):
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return round(parsed, digits)


def summarize_snapshot(snapshot, peer, *, local=False, scheme="http", latency_ms=None, history=None):
    """Extract compact telemetry summary for a multi-PC module card."""
    ip = peer["address"]
    port = peer["port"]
    peer_id = peer["id"]

    sensors = snapshot.get("sensors") if isinstance(snapshot.get("sensors"), dict) else {}
    cpu_sensors = sensors.get("cpu") if isinstance(sensors.get("cpu"), dict) else {}
    gpu_sensors = sensors.get("gpu") if isinstance(sensors.get("gpu"), dict) else {}

    physical_cores = snapshot.get("physical_cores")
    logical_cores = snapshot.get("cores")
    core_loads = physical_cores if isinstance(physical_cores, list) and physical_cores else (
        logical_cores if isinstance(logical_cores, list) else []
    )
    compact_cores = [_num(val, 0) or 0.0 for val in core_loads[:16]]

    cpu_percent = _num(snapshot.get("cpu"), 1)
    cpu_temp = _num(snapshot.get("cpu_temperature"), 1)
    if cpu_temp is None:
        cpu_temp = _num(cpu_sensors.get("temperature"), 1)
    cpu_power = _num(cpu_sensors.get("power_w"), 1)
    cpu_clock = _num(cpu_sensors.get("clock_mhz"), 0)

    ram_raw = snapshot.get("ram") if isinstance(snapshot.get("ram"), dict) else {}
    ram_used = int(ram_raw.get("used") or 0)
    ram_total = int(ram_raw.get("total") or 0)
    ram_percent = _num(ram_raw.get("percent"), 1)

    igpu_raw = snapshot.get("igpu") if isinstance(snapshot.get("igpu"), dict) else None
    igpu_summary = None
    shared_percent = 0.0
    if igpu_raw:
        shared_bytes = int(igpu_raw.get("shared_bytes") or 0)
        if ram_total > 0 and shared_bytes > 0:
            shared_percent = round(min(100.0, shared_bytes * 100.0 / ram_total), 1)
        igpu_summary = {
            "model": str(igpu_raw.get("name") or igpu_raw.get("model") or "iGPU"),
            "usage": _num(igpu_raw.get("usage"), 1),
            "temperature": _num(igpu_raw.get("temperature"), 1),
            "shared_bytes": shared_bytes,
        }

    gpus_raw = snapshot.get("gpus") if isinstance(snapshot.get("gpus"), list) else []
    primary_gpu = None
    if gpus_raw:
        first = gpus_raw[0] if isinstance(gpus_raw[0], dict) else {}
        used_mb = _num(first.get("used"), 0)
        total_mb = _num(first.get("total"), 0)
        vram_pct = None
        if used_mb is not None and total_mb and total_mb > 0:
            vram_pct = round(min(100.0, max(0.0, used_mb * 100.0 / total_mb)), 1)
        primary_gpu = {
            "name": str(first.get("name") or "GPU"),
            "usage": _num(first.get("usage"), 1),
            "used_mb": used_mb,
            "total_mb": total_mb,
            "vram_percent": vram_pct,
            "temperature": _num(first.get("temperature"), 1),
            "power_w": _num(first.get("power_w"), 1) or _num(gpu_sensors.get("power_w"), 1),
            "clock_mhz": _num(first.get("clock_mhz"), 0) or _num(gpu_sensors.get("clock_mhz"), 0),
            "pcie_rx": int(first.get("pcie_rx") or 0),
            "pcie_tx": int(first.get("pcie_tx") or 0),
        }

    drives_raw = snapshot.get("drives") if isinstance(snapshot.get("drives"), list) else []
    total_read = 0
    total_write = 0
    max_disk_temp = None
    compact_drives = []
    for drive in drives_raw:
        if not isinstance(drive, dict):
            continue
        rates = drive.get("rates") if isinstance(drive.get("rates"), list) and len(drive.get("rates")) >= 2 else [0, 0]
        r_bps = int(rates[0] or 0)
        w_bps = int(rates[1] or 0)
        total_read += r_bps
        total_write += w_bps
        smart = drive.get("smart") if isinstance(drive.get("smart"), dict) else {}
        d_temp = _num(smart.get("temperature"), 0)
        if d_temp is not None and (max_disk_temp is None or d_temp > max_disk_temp):
            max_disk_temp = d_temp
        if len(compact_drives) < 6:
            compact_drives.append({
                "name": str(drive.get("name") or ""),
                "model": str(drive.get("model") or ""),
                "read_bps": r_bps,
                "write_bps": w_bps,
                "temp": d_temp,
                "health": smart.get("health"),
                "wear": smart.get("wear"),
            })

    if not drives_raw and isinstance(snapshot.get("disk"), list) and len(snapshot["disk"]) >= 2:
        total_read = int(snapshot["disk"][0] or 0)
        total_write = int(snapshot["disk"][1] or 0)

    net_raw = snapshot.get("network") if isinstance(snapshot.get("network"), list) and len(snapshot["network"]) >= 2 else [0, 0]
    alerts_raw = snapshot.get("alerts") if isinstance(snapshot.get("alerts"), list) else []
    compact_alerts = [
        {
            "id": str(a.get("id") or ""),
            "severity": str(a.get("level") or a.get("severity") or "warning"),
            "metric": str(a.get("id") or a.get("metric") or ""),
            "title": str(a.get("title") or a.get("message") or "Alert"),
            "message": str(a.get("title") or a.get("message") or a.get("detail") or "Alert"),
            "detail": str(a.get("detail") or ""),
        }
        for a in alerts_raw[:8]
        if isinstance(a, dict)
    ]

    host_name = peer.get("label") or str(snapshot.get("host") or ip)
    return {
        "id": peer_id,
        "ip": ip,
        "port": port,
        "local": local,
        "scheme": scheme,
        "url": f"{scheme}://{ip}:{port}/",
        "online": True,
        "error": None,
        "latency_ms": latency_ms,
        "sampled_at": snapshot.get("sampled_at") or int(time.time() * 1000),
        "host": host_name,
        "raw_host": str(snapshot.get("host") or ip),
        "label": peer.get("label") or "",
        "uptime": int(snapshot.get("uptime") or 0),
        "cpu_model": str(snapshot.get("cpu_model") or ""),
        "cpu": {
            "percent": cpu_percent,
            "temperature": cpu_temp,
            "power_w": cpu_power,
            "clock_mhz": cpu_clock,
            "cores": compact_cores,
        },
        "igpu": igpu_summary,
        "gpu": primary_gpu,
        "gpu_count": len(gpus_raw),
        "ram": {
            "used": ram_used,
            "total": ram_total,
            "percent": ram_percent,
            "shared_percent": shared_percent,
        },
        "ssd": {
            "read_bps": total_read,
            "write_bps": total_write,
            "max_temp": max_disk_temp,
            "drive_count": len(drives_raw),
            "drives": compact_drives,
        },
        "network": {
            "rx_bps": int(net_raw[0] or 0),
            "tx_bps": int(net_raw[1] or 0),
            "interface": str(snapshot.get("interface") or ""),
        },
        "alerts": compact_alerts,
        "history": list(history["load"]) if history else [],
        "ssd_history": list(history["ssd"]) if history else [],
    }


def offline_summary(peer, error_message, *, scheme="https", history=None):
    ip = peer["address"]
    port = peer["port"]
    return {
        "id": peer["id"],
        "ip": ip,
        "port": port,
        "local": False,
        "scheme": scheme,
        "url": f"{scheme}://{ip}:{port}/",
        "online": False,
        "error": error_message,
        "latency_ms": None,
        "sampled_at": int(time.time() * 1000),
        "host": peer.get("label") or ip,
        "raw_host": ip,
        "label": peer.get("label") or "",
        "uptime": 0,
        "cpu_model": "",
        "cpu": {"percent": None, "temperature": None, "power_w": None, "clock_mhz": None, "cores": []},
        "igpu": None,
        "gpu": None,
        "gpu_count": 0,
        "ram": {"used": 0, "total": 0, "percent": None, "shared_percent": 0.0},
        "ssd": {"read_bps": 0, "write_bps": 0, "max_temp": None, "drive_count": 0, "drives": []},
        "network": {"rx_bps": 0, "tx_bps": 0, "interface": ""},
        "alerts": [],
        "history": list(history["load"]) if history else [],
        "ssd_history": list(history["ssd"]) if history else [],
    }


def _http_fetch_json(ip, port, use_tls, timeout=2.5):
    conn = None
    try:
        if use_tls:
            ctx = ssl._create_unverified_context()
            conn = http.client.HTTPSConnection(ip, port, timeout=timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(ip, port, timeout=timeout)
        conn.request("GET", "/api/status", headers={"Host": f"{ip}:{port}", "Accept": "application/json"})
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("Odpowiedź przekracza limit rozmiaru.")
        if resp.status == 403:
            raise PermissionError("Brak dostępu (sprawdź viewer_ips na tym komputerze).")
        if resp.status == 503:
            raise RuntimeError("Oczekiwanie na pierwsze pomiary.")
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or "host" not in data or "cpu" not in data:
            raise ValueError("Nieprawidłowa odpowiedź serwera Stan PC.")
        return data
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def fetch_remote_status(ip, port, preferred_scheme="https", timeout=2.5):
    """Fetch /api/status from a LAN peer, trying preferred scheme then fallback."""
    schemes = ("https", "http") if preferred_scheme == "https" else ("http", "https")
    last_error = None
    start = time.monotonic()
    for scheme in schemes:
        try:
            data = _http_fetch_json(ip, port, use_tls=(scheme == "https"), timeout=timeout)
            latency = max(1, int((time.monotonic() - start) * 1000))
            return data, scheme, latency
        except (PermissionError, RuntimeError, ValueError) as error:
            # HTTP-level error means the scheme worked, don't retry opposite scheme.
            raise error
        except (ssl.SSLError, http.client.HTTPException, OSError) as error:
            last_error = error
            continue
    raise ConnectionError(f"Brak połączenia ({last_error or 'timeout'})")


class FleetManager:
    """Thread-safe manager for multi-PC fleet monitoring and LAN discovery."""

    def __init__(self, local_address, local_port, local_subnet, monitor, config_path, initial_peers=None, local_scheme_fn=None):
        self.local_address = str(local_address)
        self.local_port = int(local_port)
        self.local_id = f"{self.local_address}:{self.local_port}"
        self.local_subnet = local_subnet
        self.monitor = monitor
        self.config_path = Path(config_path) if config_path else None
        self._scheme_fn = local_scheme_fn or (lambda: "http")

        self._lock = threading.Lock()
        self._peers = [
            peer for peer in (validate_fleet_config(initial_peers) if initial_peers else [])
            if peer["id"] != self.local_id
        ]
        self._schemes = {}
        self._history = {}
        self._cache_time = 0.0
        self._cache_payload = None
        self._poll_lock = threading.Lock()

    def _record_history(self, peer_id, summary):
        entry = self._history.setdefault(peer_id, {
            "load": deque(maxlen=SPARKLINE_LEN),
            "ssd": deque(maxlen=SPARKLINE_LEN),
        })
        if summary["online"]:
            cpu = summary["cpu"]["percent"] or 0.0
            ram = summary["ram"]["percent"] or 0.0
            gpu = (summary["gpu"]["usage"] if summary["gpu"] else (summary["igpu"]["usage"] if summary["igpu"] else 0.0)) or 0.0
            combined = round(min(100.0, max(0.0, cpu * 0.45 + gpu * 0.35 + ram * 0.20)), 1)
            ssd_mb = round((summary["ssd"]["read_bps"] + summary["ssd"]["write_bps"]) / (1024 * 1024), 1)
            entry["load"].append(combined)
            entry["ssd"].append(ssd_mb)
        else:
            entry["load"].append(0.0)
            entry["ssd"].append(0.0)
        return entry

    def get_peers(self):
        with self._lock:
            return [dict(p) for p in self._peers]

    def _save_config_peers(self, peers):
        if not self.config_path:
            return
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig")) if self.config_path.exists() else {}
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        serialized = []
        for peer in peers:
            if peer.get("label") or peer["port"] != DEFAULT_PORT:
                item = {"address": peer["address"], "port": peer["port"]}
                if peer.get("label"):
                    item["label"] = peer["label"]
                serialized.append(item)
            else:
                serialized.append(peer["address"])
        data["fleet"] = serialized
        self.config_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def add_peer(self, address, port=DEFAULT_PORT, label=""):
        spec = {"address": address, "port": port}
        if label:
            spec["label"] = label
        peer = parse_peer_spec(spec)
        if peer["id"] == self.local_id:
            raise ValueError("Ten komputer jest już na liście jako host lokalny.")
        with self._lock:
            existing = next((p for p in self._peers if p["id"] == peer["id"]), None)
            if existing:
                if peer.get("label"):
                    existing["label"] = peer["label"]
            else:
                if len(self._peers) >= MAX_PEERS:
                    raise ValueError(f"Maksymalna liczba zdalnych komputerów to {MAX_PEERS}.")
                self._peers.append(peer)
            snapshot_peers = [dict(p) for p in self._peers]
            self._cache_time = 0.0
        self._save_config_peers(snapshot_peers)
        return peer

    def remove_peer(self, peer_id):
        if peer_id == self.local_id:
            raise ValueError("Nie można usunąć lokalnego hosta.")
        with self._lock:
            before = len(self._peers)
            self._peers = [p for p in self._peers if p["id"] != peer_id]
            removed = len(self._peers) != before
            self._history.pop(peer_id, None)
            self._schemes.pop(peer_id, None)
            snapshot_peers = [dict(p) for p in self._peers]
            self._cache_time = 0.0
        if removed:
            self._save_config_peers(snapshot_peers)
        return removed

    def _poll_one_remote(self, peer):
        peer_id = peer["id"]
        with self._lock:
            preferred = self._schemes.get(peer_id, self._scheme_fn())
        try:
            data, scheme, latency = fetch_remote_status(peer["address"], peer["port"], preferred_scheme=preferred)
            with self._lock:
                self._schemes[peer_id] = scheme
                summary = summarize_snapshot(data, peer, local=False, scheme=scheme, latency_ms=latency)
                hist = self._record_history(peer_id, summary)
                summary["history"] = list(hist["load"])
                summary["ssd_history"] = list(hist["ssd"])
            return summary
        except Exception as error:
            with self._lock:
                summary = offline_summary(peer, str(error), scheme=preferred)
                hist = self._record_history(peer_id, summary)
                summary["history"] = list(hist["load"])
                summary["ssd_history"] = list(hist["ssd"])
            return summary

    def poll_all(self, force=False):
        now = time.monotonic()
        with self._lock:
            if not force and self._cache_payload is not None and (now - self._cache_time) < 1.4:
                return self._cache_payload

        with self._poll_lock:
            now = time.monotonic()
            with self._lock:
                if not force and self._cache_payload is not None and (now - self._cache_time) < 1.4:
                    return self._cache_payload
                peers = [dict(p) for p in self._peers]

            local_peer = {"id": self.local_id, "address": self.local_address, "port": self.local_port}
            local_scheme = self._scheme_fn()
            local_snap = self.monitor.snapshot if self.monitor is not None else None
            if local_snap is not None:
                with self._lock:
                    local_summary = summarize_snapshot(local_snap, local_peer, local=True, scheme=local_scheme, latency_ms=0)
                    hist = self._record_history(self.local_id, local_summary)
                    local_summary["history"] = list(hist["load"])
                    local_summary["ssd_history"] = list(hist["ssd"])
            else:
                with self._lock:
                    local_summary = offline_summary(local_peer, "Oczekiwanie na pomiary", scheme=local_scheme)
                    local_summary["local"] = True

            remote_summaries = []
            if peers:
                workers = min(8, len(peers))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    remote_summaries = list(pool.map(self._poll_one_remote, peers))

            nodes = [local_summary, *remote_summaries]
            online_count = sum(1 for n in nodes if n["online"])
            alert_count = sum(len(n["alerts"]) for n in nodes if n["online"])
            payload = {
                "local_id": self.local_id,
                "sampled_at": int(time.time() * 1000),
                "online_count": online_count,
                "total_count": len(nodes),
                "alert_count": alert_count,
                "nodes": nodes,
            }
            with self._lock:
                self._cache_payload = payload
                self._cache_time = time.monotonic()
            return payload

    def discover_lan(self, port=DEFAULT_PORT, connect_timeout=0.22):
        """Scan local /24 subnet for active Stan PC servers on the given port."""
        local_ip = ipaddress.IPv4Address(self.local_address)
        if local_ip.is_loopback:
            return []
        # Limit discovery to a /24 around the local IP to keep scans sub-second.
        scan_net = ipaddress.IPv4Network(f"{local_ip}/24", strict=False)
        candidates = [str(ip) for ip in scan_net.hosts() if str(ip) != self.local_address]
        existing_ids = {p["id"] for p in self.get_peers()} | {self.local_id}

        def probe(ip_text):
            try:
                with socket.create_connection((ip_text, port), timeout=connect_timeout):
                    pass
            except OSError:
                return None
            try:
                data, scheme, latency = fetch_remote_status(ip_text, port, preferred_scheme=self._scheme_fn(), timeout=1.5)
                peer_id = f"{ip_text}:{port}"
                return {
                    "id": peer_id,
                    "address": ip_text,
                    "port": port,
                    "host": str(data.get("host") or ip_text),
                    "cpu_model": str(data.get("cpu_model") or ""),
                    "scheme": scheme,
                    "latency_ms": latency,
                    "already_added": peer_id in existing_ids,
                }
            except PermissionError:
                peer_id = f"{ip_text}:{port}"
                return {
                    "id": peer_id,
                    "address": ip_text,
                    "port": port,
                    "host": ip_text,
                    "cpu_model": "Wymaga dodania IP w viewer_ips",
                    "scheme": self._scheme_fn(),
                    "latency_ms": None,
                    "already_added": peer_id in existing_ids,
                }
            except Exception:
                return None

        found = []
        with ThreadPoolExecutor(max_workers=48) as pool:
            for item in pool.map(probe, candidates):
                if item is not None:
                    found.append(item)
        found.sort(key=lambda item: ipaddress.IPv4Address(item["address"]))
        return found
