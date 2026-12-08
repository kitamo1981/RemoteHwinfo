"""Broader integrated and dedicated GPU detection across Windows and Linux."""
import math
import re
from pathlib import Path

AMD_IGPU_PATTERNS = tuple(
    (re.compile(pat, re.IGNORECASE), model)
    for pat, model in (
        (r"\b(?:AI\s+9\s+HX\s+37\d)\b", "Radeon 890M"),
        (r"\b(?:AI\s+9\s+365)\b", "Radeon 880M"),
        (r"\b(?:AI\s+7\s+350|AI\s+5\s+340)\b", "Radeon 860M"),
        (r"\b(?:8745HS?|8845HS?|8840[HU]S?|8945HS?|7840[HU]S?|7940[HU]S?|Z1\s+Extreme)\b", "Radeon 780M"),
        (r"\b(?:8645HS?|8640[HU]S?|7640[HU]S?)\b", "Radeon 760M"),
        (r"\b(?:8540U|7540U|Z1)\b", "Radeon 740M"),
        (r"\b(?:7735[HU]S?|6900H[XS]?|6800[HU]S?)\b", "Radeon 680M"),
        (r"\b(?:7535[HU]S?|6600[HU]S?)\b", "Radeon 660M"),
        (r"\b(?:7[56789]\d{2}[A-Z]*|9[56789]\d{2}[A-Z]*)\b", "Radeon Graphics"),
        (r"\b(?:5[3567]00G|4[367]00G|3[24]00G|2[24]00G)\b", "Radeon Vega Graphics"),
    )
)
AMD_APU_DEVICE_IDS = {"15BF", "15C8", "150E", "1681", "164E", "1638", "1636", "15D8", "15DD", "164C", "15E7"}

AMD_DISCRETE_RE = re.compile(r"\b(?:rx\s*\d{3,4}|radeon\s+pro|firepro|instinct|radeon\s+vii|vega\s+(?:56|64)|w\d{4}|r[79]\s+\d{3})\b", re.IGNORECASE)
AMD_INTEGRATED_NAME_RE = re.compile(r"\b(?:610m|660m|680m|740m|760m|780m|860m|880m|890m|vega\s*(?:3|6|7|8|10|11)|radeon(?:\(tm\))?\s+graphics)\b", re.IGNORECASE)
INTEL_DISCRETE_RE = re.compile(r"\barc\s*(?:a\d{3}|b\d{3}|pro)\b", re.IGNORECASE)
INTEL_INTEGRATED_RE = re.compile(r"\b(?:uhd|hd)\s+graphics|\biris\s+(?:xe|plus|pro)?\s*graphics|\bintel\s+arc\s+graphics\b", re.IGNORECASE)
_VENDOR_RE = re.compile(r"^(?:nvidia|advanced micro devices|amd)\s+")
_TM_RE = re.compile(r"\s*\((?:r|tm)\)", re.IGNORECASE)
_DEV_ID_RE = re.compile(r"DEV_([0-9A-F]{4})")
_INTEL_610_RE = re.compile(r"PCI\\VEN_8086&DEV_9BA8(?:&|$)")
_PENTIUM_RE = re.compile(r"\bPentium(?:\(R\))?\s+Gold\s+G6405T?\b", re.IGNORECASE)
_RYZEN_8745_RE = re.compile(r"\b8745HS?\b", re.IGNORECASE)
_RYZEN_RE = re.compile(r"\bRyzen\b", re.IGNORECASE)
_RYZEN_F_RE = re.compile(r"\b\d{4}F\b", re.IGNORECASE)
_CARD_RE = re.compile(r"card\d+")


def device_name(name):
    return _VENDOR_RE.sub("", (name or "").strip().casefold())


def temperature_device_name(name):
    return device_name(_TM_RE.sub("", name or ""))


def valid_temperature(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 < value <= 200


def gpu_temperature(temperatures, *names):
    keys = {temperature_device_name(n) for n in names if n}
    readings = [v for k in keys for v in temperatures.get(k, ())]
    return round(readings[0], 1) if readings else None


def integrated_gpu_model(cpu):
    if not cpu:
        return None
    if _PENTIUM_RE.search(cpu):
        return "Intel UHD Graphics 610"
    if _RYZEN_8745_RE.search(cpu):
        return "Radeon 780M"
    if _RYZEN_RE.search(cpu) and not _RYZEN_F_RE.search(cpu):
        return next((model for rx, model in AMD_IGPU_PATTERNS if rx.search(cpu)), None)
    return None


def _pci_dev_id(device_id):
    m = _DEV_ID_RE.search((device_id or "").upper())
    return m[1] if m else ""


def _vram_total_mib(card, video_controllers):
    dev, name = (card.get("device") or "").upper(), device_name(card.get("name"))
    for ctrl in video_controllers or ():
        c_dev, c_name = (ctrl.get("device") or "").upper(), device_name(ctrl.get("name"))
        if (dev and dev == c_dev) or (name and name == c_name):
            ram = ctrl.get("vram_bytes")
            if isinstance(ram, (int, float)) and ram > 0:
                return round(ram / 1048576)
    return None


def _is_intel_integrated(name, device, total_mib):
    if _INTEL_610_RE.match(device):
        return True
    if INTEL_DISCRETE_RE.search(name):
        return False
    return bool(INTEL_INTEGRATED_RE.search(name)) or total_mib is None or total_mib < 2048


def _is_amd_integrated(name, device, model_hint, total_mib):
    if AMD_DISCRETE_RE.search(name):
        return False
    return (
        _pci_dev_id(device) in AMD_APU_DEVICE_IDS
        or bool(AMD_INTEGRATED_NAME_RE.search(name))
        or bool(model_hint and "radeon" in model_hint.casefold() and (total_mib is None or total_mib <= 2048))
    )


def windows_classify_gpus(nvidia_gpus, identifiers, adapters, temperatures, video_controllers=None, igpu_hint=None):
    """Classify Windows display devices into dedicated GPUs (NVIDIA/AMD/Intel) and integrated GPU."""
    dedicated, igpu_candidates, extra_dedicated = [], [], []
    known_names = {device_name(g["name"]) for g in nvidia_gpus}

    for card in identifiers or ():
        raw_name, device = (card.get("name") or "").strip(), (card.get("device") or "").upper()
        if not device.startswith("PCI\\") or not raw_name:
            continue
        clean_name = _TM_RE.sub("", raw_name).strip()
        total_mib = _vram_total_mib(card, video_controllers)

        if device.startswith("PCI\\VEN_10DE&"):
            if device_name(raw_name) not in known_names:
                extra_dedicated.append((raw_name, card, total_mib))
        elif device.startswith("PCI\\VEN_8086&"):
            if _is_intel_integrated(clean_name, device, total_mib):
                display = "Intel UHD Graphics 610" if (_INTEL_610_RE.match(device) or (clean_name.casefold() == "intel uhd graphics" and igpu_hint == "Intel UHD Graphics 610")) else clean_name
                igpu_candidates.append((display, card))
            else:
                extra_dedicated.append((clean_name, card, total_mib))
        elif device.startswith("PCI\\VEN_1002&"):
            if _is_amd_integrated(clean_name, device, igpu_hint, total_mib):
                norm = device_name(raw_name)
                if "780m" in norm or (igpu_hint == "Radeon 780M" and (_pci_dev_id(device) == "15BF" or norm in {"radeon(tm) graphics", "radeon graphics"})):
                    display = "Radeon 780M"
                elif igpu_hint and norm in {"radeon(tm) graphics", "radeon graphics"}:
                    display = igpu_hint
                else:
                    display = clean_name
                igpu_candidates.append((display, card))
            else:
                extra_dedicated.append((clean_name, card, total_mib))

    for gpu in nvidia_gpus:
        name = device_name(gpu["name"])
        matching = [c["luid"] for c in (identifiers or ()) if device_name(c.get("name")) == name and c.get("luid")]
        extra = adapters.get(matching[0], {}) if len(matching) == 1 else {}
        vals = [v for v in (gpu.get("usage"), extra.get("usage")) if v is not None]
        temp = gpu.get("temperature") if valid_temperature(gpu.get("temperature")) else gpu_temperature(temperatures, gpu["name"])
        dedicated.append(dict(gpu, usage=max(vals, default=None), used=extra["used"] if extra.get("used") is not None else gpu.get("used"), temperature=temp))

    for display_name, card, total_mib in extra_dedicated:
        extra = adapters.get(card.get("luid"), {}) if card.get("luid") else {}
        dedicated.append(dict(
            name=display_name, usage=extra.get("usage"), used=extra.get("used"), total=total_mib,
            temperature=gpu_temperature(temperatures, display_name, card.get("name")), pcie_rx=None, pcie_tx=None,
        ))

    igpu = None
    if igpu_candidates:
        exact = [c for c in igpu_candidates if igpu_hint and c[0].casefold() == igpu_hint.casefold()]
        name, card = (exact or igpu_candidates)[0]
        luid = card.get("luid")
        metrics = adapters.get(luid, {}) if luid else (next(iter(adapters.values())) if len(identifiers or ()) == 1 and len(adapters) == 1 else {})
        igpu = dict(metrics, name=name, temperature=gpu_temperature(temperatures, name, card.get("name")))
    elif igpu_hint and not dedicated:
        igpu = dict(name=igpu_hint, temperature=gpu_temperature(temperatures, igpu_hint))
    return dedicated, igpu


def _sysfs_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _sysfs_int(path):
    text = _sysfs_text(path)
    try:
        return int(text, 0) if text else None
    except ValueError:
        return None


def _hwmon_temp(path):
    raw = _sysfs_int(path)
    val = raw / 1000.0 if raw is not None else None
    return round(val, 1) if val is not None and valid_temperature(val) else None


def linux_detect_gpus(cpu_model_name="", nvidia_gpus=(), root=Path("/sys/class/drm")):
    """Discover AMD and Intel GPUs dynamically on Linux via /sys/class/drm."""
    igpu_hint = integrated_gpu_model(cpu_model_name)
    dedicated, igpu = list(nvidia_gpus), None
    if not root.is_dir():
        return dedicated, ({"name": igpu_hint} if igpu_hint else None)

    for device in sorted((c / "device" for c in root.glob("card*") if _CARD_RE.fullmatch(c.name)), key=lambda p: p.parent.name):
        vendor, dev_id = _sysfs_int(device / "vendor"), _sysfs_int(device / "device")
        if vendor not in {0x1002, 0x8086}:
            continue
        drivers = {"amdgpu"} if vendor == 0x1002 else {"i915", "xe"}
        temp = power_w = fan_rpm = None
        hwmon = device / "hwmon"
        if hwmon.is_dir():
            for chip in hwmon.glob("hwmon*"):
                if _sysfs_text(chip / "name") not in drivers:
                    continue
                temp = temp or _hwmon_temp(chip / "temp1_input")
                raw_p = _sysfs_int(chip / "power1_average") or _sysfs_int(chip / "power1_input")
                if raw_p is not None and raw_p >= 0:
                    power_w = round(raw_p / 1_000_000.0, 1)
                raw_f = _sysfs_int(chip / "fan1_input")
                if raw_f is not None and raw_f >= 0:
                    fan_rpm = raw_f

        usage = _sysfs_int(device / "gpu_busy_percent")
        v_used, v_total, gtt = _sysfs_int(device / "mem_info_vram_used"), _sysfs_int(device / "mem_info_vram_total"), _sysfs_int(device / "mem_info_gtt_used")
        dev_hex = f"{dev_id:04X}" if dev_id is not None else ""

        def add_discrete(prefix):
            dedicated.append({
                "name": f"{prefix} ({dev_hex})" if dev_hex else prefix, "usage": usage,
                "used": round(v_used / 1048576, 1) if v_used is not None else None,
                "total": round(v_total / 1048576) if v_total is not None else None,
                "temperature": temp, "power_w": power_w, "fan_rpm": fan_rpm, "pcie_rx": None, "pcie_tx": None,
            })

        if vendor == 0x1002:
            if dev_hex in AMD_APU_DEVICE_IDS or (v_total is not None and v_total <= 2 * 1024**3) or (v_total is None and gtt is not None):
                igpu = {
                    "name": "Radeon 780M" if dev_hex == "15BF" else (igpu_hint or f"AMD Radeon iGPU ({dev_hex or 'APU'})"),
                    "usage": usage, "temperature": temp, "gtt_bytes": gtt, "dedicated_bytes": v_used, "power_w": power_w,
                }
            else:
                add_discrete("AMD Radeon GPU")
        else:
            if (dev_id is not None and (dev_id & 0xFF00) in {0x5600, 0xE200}) or (v_total is not None and v_total >= 2 * 1024**3):
                add_discrete("Intel Arc GPU")
            else:
                igpu = {"name": "Intel UHD Graphics 610" if dev_hex == "9BA8" else (igpu_hint or "Intel Integrated Graphics"), "usage": usage, "temperature": temp, "power_w": power_w}

    return dedicated, igpu
