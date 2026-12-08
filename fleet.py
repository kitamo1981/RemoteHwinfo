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
_TLS_CTX = ssl._create_unverified_context()


def is_allowed_lan_ip(ip_obj):
    return isinstance(ip_obj, ipaddress.IPv4Address) and (
        ip_obj.is_loopback or any(ip_obj in net for net in LAN_RANGES)
    )


def parse_peer_spec(entry):
    """Validate a single fleet peer entry (string 'ip[:port]' or dict)."""
    label, port = "", DEFAULT_PORT
    if isinstance(entry, str):
        raw = entry.strip()
        if not raw:
            raise ValueError("Adres hosta we flocie nie może być pusty.")
        if ":" in raw:
            addr_str, p_str = raw.rsplit(":", 1)
            if not p_str.isdecimal():
                raise ValueError(f"Nieprawidłowy port hosta: {raw}")
            port = int(p_str)
        else:
            addr_str = raw
    elif isinstance(entry, dict):
        extra = set(entry) - {"id", "address", "port", "label"}
        if extra:
            raise ValueError("Nieznane pola wpisu floty: " + ", ".join(sorted(extra)))
        addr_str = str(entry.get("address") or "").strip()
        if entry.get("port") is not None:
            if isinstance(entry["port"], bool) or not isinstance(entry["port"], int):
                raise ValueError("Port hosta we flocie musi być liczbą całkowitą.")
            port = entry["port"]
        if entry.get("label") is not None:
            if not isinstance(entry["label"], str):
                raise ValueError("Etykieta hosta we flocie musi być tekstem.")
            label = entry["label"].strip()[:48]
    else:
        raise ValueError("Każdy wpis w polu fleet musi być adresem IPv4 lub obiektem.")

    try:
        ip_obj = ipaddress.IPv4Address(addr_str.strip())
    except ValueError as error:
        raise ValueError(f"Nieprawidłowy adres IPv4 we flocie: {addr_str!r}") from error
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
    peers, seen = [], set()
    for item in raw:
        peer = parse_peer_spec(item)
        if peer["id"] not in seen:
            seen.add(peer["id"])
            peers.append(peer)
            if len(peers) > MAX_PEERS:
                raise ValueError(f"Maksymalna liczba komputerów we flocie to {MAX_PEERS}.")
    return peers


def _num(value, digits=1):
    if value is None or isinstance(value, bool):
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _base_summary(peer, *, local=False, scheme="http", online=False, error=None, latency_ms=None, history=None):
    ip, port = peer["address"], peer["port"]
    return {
        "id": peer["id"], "ip": ip, "port": port, "local": local, "scheme": scheme,
        "url": f"{scheme}://{ip}:{port}/", "online": online, "error": error,
        "latency_ms": latency_ms, "sampled_at": int(time.time() * 1000),
        "host": peer.get("label") or ip, "raw_host": ip, "label": peer.get("label") or "",
        "uptime": 0, "cpu_model": "",
        "cpu": {"percent": None, "temperature": None, "power_w": None, "clock_mhz": None, "cores": []},
        "igpu": None, "gpu": None, "gpu_count": 0,
        "ram": {"used": 0, "total": 0, "percent": None, "shared_percent": 0.0},
        "ssd": {"read_bps": 0, "write_bps": 0, "max_temp": None, "drive_count": 0, "drives": []},
        "network": {"rx_bps": 0, "tx_bps": 0, "interface": ""},
        "alerts": [],
        "history": list(history["load"]) if history else [],
        "ssd_history": list(history["ssd"]) if history else [],
    }


def offline_summary(peer, error_message, *, scheme="https", history=None):
    return _base_summary(peer, local=False, scheme=scheme, online=False, error=error_message, history=history)


def summarize_snapshot(snapshot, peer, *, local=False, scheme="http", latency_ms=None, history=None):
    """Extract compact telemetry summary for a multi-PC module card."""
    out = _base_summary(peer, local=local, scheme=scheme, online=True, latency_ms=latency_ms, history=history)
    sensors = snapshot.get("sensors") if isinstance(snapshot.get("sensors"), dict) else {}
    cpu_s = sensors.get("cpu") if isinstance(sensors.get("cpu"), dict) else {}
    gpu_s = sensors.get("gpu") if isinstance(sensors.get("gpu"), dict) else {}

    cores = snapshot.get("physical_cores") or snapshot.get("cores") or []
    ram = snapshot.get("ram") if isinstance(snapshot.get("ram"), dict) else {}
    ram_total = int(ram.get("total") or 0)
    igpu = snapshot.get("igpu") if isinstance(snapshot.get("igpu"), dict) else None
    shared_bytes = int(igpu.get("shared_bytes") or 0) if igpu else 0
    shared_pct = round(min(100.0, shared_bytes * 100.0 / ram_total), 1) if ram_total > 0 and shared_bytes > 0 else 0.0

    gpus = snapshot.get("gpus") if isinstance(snapshot.get("gpus"), list) else []
    primary_gpu = None
    if gpus and isinstance(gpus[0], dict):
        g = gpus[0]
        used_mb, total_mb = _num(g.get("used"), 0), _num(g.get("total"), 0)
        primary_gpu = {
            "name": str(g.get("name") or "GPU"), "usage": _num(g.get("usage"), 1),
            "used_mb": used_mb, "total_mb": total_mb,
            "vram_percent": round(min(100.0, max(0.0, used_mb * 100.0 / total_mb)), 1) if used_mb is not None and total_mb else None,
            "temperature": _num(g.get("temperature"), 1),
            "power_w": _num(g.get("power_w"), 1) or _num(gpu_s.get("power_w"), 1),
            "clock_mhz": _num(g.get("clock_mhz"), 0) or _num(gpu_s.get("clock_mhz"), 0),
            "pcie_rx": int(g.get("pcie_rx") or 0), "pcie_tx": int(g.get("pcie_tx") or 0),
        }

    drives = snapshot.get("drives") if isinstance(snapshot.get("drives"), list) else []
    total_r = total_w = 0
    max_temp = None
    compact_drives = []
    for d in drives:
        if not isinstance(d, dict):
            continue
        rates = d.get("rates") if isinstance(d.get("rates"), list) and len(d.get("rates")) >= 2 else (0, 0)
        r_bps, w_bps = int(rates[0] or 0), int(rates[1] or 0)
        total_r += r_bps
        total_w += w_bps
        smart = d.get("smart") if isinstance(d.get("smart"), dict) else {}
        d_temp = _num(smart.get("temperature"), 0)
        if d_temp is not None and (max_temp is None or d_temp > max_temp):
            max_temp = d_temp
        if len(compact_drives) < 6:
            compact_drives.append({
                "name": str(d.get("name") or ""), "model": str(d.get("model") or ""),
                "read_bps": r_bps, "write_bps": w_bps, "temp": d_temp,
                "health": smart.get("health"), "wear": smart.get("wear"),
            })
    if not drives and isinstance(snapshot.get("disk"), list) and len(snapshot["disk"]) >= 2:
        total_r, total_w = int(snapshot["disk"][0] or 0), int(snapshot["disk"][1] or 0)

    net = snapshot.get("network") if isinstance(snapshot.get("network"), list) and len(snapshot["network"]) >= 2 else (0, 0)
    raw_host = str(snapshot.get("host") or peer["address"])
    out.update({
        "sampled_at": snapshot.get("sampled_at") or out["sampled_at"],
        "host": peer.get("label") or raw_host, "raw_host": raw_host,
        "uptime": int(snapshot.get("uptime") or 0), "cpu_model": str(snapshot.get("cpu_model") or ""),
        "cpu": {
            "percent": _num(snapshot.get("cpu"), 1),
            "temperature": _num(snapshot.get("cpu_temperature"), 1) or _num(cpu_s.get("temperature"), 1),
            "power_w": _num(cpu_s.get("power_w"), 1), "clock_mhz": _num(cpu_s.get("clock_mhz"), 0),
            "cores": [_num(v, 0) or 0.0 for v in cores[:16]],
        },
        "igpu": {
            "model": str(igpu.get("name") or igpu.get("model") or "iGPU"),
            "usage": _num(igpu.get("usage"), 1), "temperature": _num(igpu.get("temperature"), 1),
            "shared_bytes": shared_bytes,
        } if igpu else None,
        "gpu": primary_gpu, "gpu_count": len(gpus),
        "ram": {"used": int(ram.get("used") or 0), "total": ram_total, "percent": _num(ram.get("percent"), 1), "shared_percent": shared_pct},
        "ssd": {"read_bps": total_r, "write_bps": total_w, "max_temp": max_temp, "drive_count": len(drives), "drives": compact_drives},
        "network": {"rx_bps": int(net[0] or 0), "tx_bps": int(net[1] or 0), "interface": str(snapshot.get("interface") or "")},
        "alerts": [
            {
                "id": str(a.get("id") or ""),
                "severity": str(a.get("level") or a.get("severity") or "warning"),
                "metric": str(a.get("id") or a.get("metric") or ""),
                "title": str(a.get("title") or a.get("message") or "Alert"),
                "message": str(a.get("title") or a.get("message") or a.get("detail") or "Alert"),
                "detail": str(a.get("detail") or ""),
            }
            for a in (snapshot.get("alerts") or [])[:8] if isinstance(a, dict)
        ],
    })
    return out


def _http_fetch_json(ip, port, use_tls, timeout=2.5):
    conn = http.client.HTTPSConnection(ip, port, timeout=timeout, context=_TLS_CTX) if use_tls else http.client.HTTPConnection(ip, port, timeout=timeout)
    try:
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
        try:
            conn.close()
        except OSError:
            pass


def fetch_remote_status(ip, port, preferred_scheme="https", timeout=2.5):
    """Fetch /api/status from a LAN peer, trying preferred scheme then fallback."""
    schemes = ("https", "http") if preferred_scheme == "https" else ("http", "https")
    last_error, start = None, time.monotonic()
    for scheme in schemes:
        try:
            data = _http_fetch_json(ip, port, use_tls=(scheme == "https"), timeout=timeout)
            return data, scheme, max(1, int((time.monotonic() - start) * 1000))
        except (PermissionError, RuntimeError, ValueError):
            raise
        except (ssl.SSLError, http.client.HTTPException, OSError) as error:
            last_error = error
    raise ConnectionError(f"Brak połączenia ({last_error or 'timeout'})")


class FleetManager:
    """Thread-safe manager for multi-PC fleet monitoring and LAN discovery."""

    def __init__(self, local_address, local_port, local_subnet, monitor, config_path, initial_peers=None, local_scheme_fn=None):
        self.local_address, self.local_port = str(local_address), int(local_port)
        self.local_id = f"{self.local_address}:{self.local_port}"
        self.local_subnet, self.monitor = local_subnet, monitor
        self.config_path = Path(config_path) if config_path else None
        self._scheme_fn = local_scheme_fn or (lambda: "http")
        self._lock, self._poll_lock = threading.Lock(), threading.Lock()
        self._peers = [p for p in (validate_fleet_config(initial_peers) if initial_peers else []) if p["id"] != self.local_id]
        self._schemes, self._history = {}, {}
        self._cache_time, self._cache_payload = 0.0, None
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="fleet")

    def close(self):
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _record_history(self, peer_id, summary):
        entry = self._history.setdefault(peer_id, {"load": deque(maxlen=SPARKLINE_LEN), "ssd": deque(maxlen=SPARKLINE_LEN)})
        if summary["online"]:
            cpu, ram = summary["cpu"]["percent"] or 0.0, summary["ram"]["percent"] or 0.0
            gpu = (summary["gpu"]["usage"] if summary["gpu"] else (summary["igpu"]["usage"] if summary["igpu"] else 0.0)) or 0.0
            entry["load"].append(round(min(100.0, max(0.0, cpu * 0.45 + gpu * 0.35 + ram * 0.20)), 1))
            entry["ssd"].append(round((summary["ssd"]["read_bps"] + summary["ssd"]["write_bps"]) / 1048576, 1))
        else:
            entry["load"].append(0.0)
            entry["ssd"].append(0.0)
        summary["history"], summary["ssd_history"] = list(entry["load"]), list(entry["ssd"])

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
        data["fleet"] = [
            ({k: p[k] for k in ("address", "port", "label") if k in p} if (p.get("label") or p["port"] != DEFAULT_PORT) else p["address"])
            for p in peers
        ]
        self.config_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def add_peer(self, address, port=DEFAULT_PORT, label=""):
        peer = parse_peer_spec({"address": address, "port": port, **({"label": label} if label else {})})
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
            summary = summarize_snapshot(data, peer, local=False, scheme=scheme, latency_ms=latency)
            with self._lock:
                self._schemes[peer_id] = scheme
                self._record_history(peer_id, summary)
        except Exception as error:
            summary = offline_summary(peer, str(error), scheme=preferred)
            with self._lock:
                self._record_history(peer_id, summary)
        return summary

    def poll_all(self, force=False):
        with self._lock:
            if not force and self._cache_payload is not None and (time.monotonic() - self._cache_time) < 1.4:
                return self._cache_payload
        with self._poll_lock:
            with self._lock:
                if not force and self._cache_payload is not None and (time.monotonic() - self._cache_time) < 1.4:
                    return self._cache_payload
                peers = [dict(p) for p in self._peers]

            local_peer = {"id": self.local_id, "address": self.local_address, "port": self.local_port}
            local_scheme = self._scheme_fn()
            local_snap = self.monitor.snapshot if self.monitor is not None else None
            if local_snap is not None:
                local_summary = summarize_snapshot(local_snap, local_peer, local=True, scheme=local_scheme, latency_ms=0)
                with self._lock:
                    self._record_history(self.local_id, local_summary)
            else:
                local_summary = _base_summary(local_peer, local=True, scheme=local_scheme, error="Oczekiwanie na pomiary")

            nodes = [local_summary, *(list(self._executor.map(self._poll_one_remote, peers)) if peers else ())]
            payload = {
                "local_id": self.local_id, "sampled_at": int(time.time() * 1000),
                "online_count": sum(1 for n in nodes if n["online"]),
                "total_count": len(nodes),
                "alert_count": sum(len(n["alerts"]) for n in nodes if n["online"]),
                "nodes": nodes,
            }
            with self._lock:
                self._cache_payload, self._cache_time = payload, time.monotonic()
            return payload

    def discover_lan(self, port=DEFAULT_PORT, connect_timeout=0.22):
        """Scan local /24 subnet for active Stan PC servers on the given port."""
        local_ip = ipaddress.IPv4Address(self.local_address)
        if local_ip.is_loopback:
            return []
        candidates = [str(ip) for ip in ipaddress.IPv4Network(f"{local_ip}/24", strict=False).hosts() if str(ip) != self.local_address]
        existing = {p["id"] for p in self.get_peers()} | {self.local_id}
        pref_scheme = self._scheme_fn()

        def probe(ip_text):
            try:
                with socket.create_connection((ip_text, port), timeout=connect_timeout):
                    pass
            except OSError:
                return None
            peer_id = f"{ip_text}:{port}"
            try:
                data, scheme, latency = fetch_remote_status(ip_text, port, preferred_scheme=pref_scheme, timeout=1.5)
                return {
                    "id": peer_id, "address": ip_text, "port": port,
                    "host": str(data.get("host") or ip_text), "cpu_model": str(data.get("cpu_model") or ""),
                    "scheme": scheme, "latency_ms": latency, "already_added": peer_id in existing,
                }
            except PermissionError:
                return {
                    "id": peer_id, "address": ip_text, "port": port, "host": ip_text,
                    "cpu_model": "Wymaga dodania IP w viewer_ips", "scheme": pref_scheme,
                    "latency_ms": None, "already_added": peer_id in existing,
                }
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=48) as pool:
            found = [item for item in pool.map(probe, candidates) if item is not None]
        found.sort(key=lambda item: ipaddress.IPv4Address(item["address"]))
        return found
