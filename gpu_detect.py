"""Broader integrated and dedicated GPU detection across Windows and Linux."""
import math
import re
from pathlib import Path

AMD_IGPU_PATTERNS = (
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

AMD_APU_DEVICE_IDS = {
    "15BF", "15C8", "150E", "1681", "164E", "1638", "1636", "15D8", "15DD", "164C", "15E7",
}

AMD_DISCRETE_RE = re.compile(
    r"\b(?:rx\s*\d{3,4}|radeon\s+pro|firepro|instinct|radeon\s+vii|vega\s+(?:56|64)|w\d{4}|r[79]\s+\d{3})\b",
    re.IGNORECASE,
)
AMD_INTEGRATED_NAME_RE = re.compile(
    r"\b(?:610m|660m|680m|740m|760m|780m|860m|880m|890m|vega\s*(?:3|6|7|8|10|11)|radeon(?:\(tm\))?\s+graphics)\b",
    re.IGNORECASE,
)
INTEL_DISCRETE_RE = re.compile(r"\barc\s*(?:a\d{3}|b\d{3}|pro)\b", re.IGNORECASE)
INTEL_INTEGRATED_RE = re.compile(
    r"\b(?:uhd|hd)\s+graphics|\biris\s+(?:xe|plus|pro)?\s*graphics|\bintel\s+arc\s+graphics\b",
    re.IGNORECASE,
)


def device_name(name):
    return re.sub(r"^(nvidia|advanced micro devices|amd)\s+", "", (name or "").strip().casefold())


def temperature_device_name(name):
    return device_name(re.sub(r"\s*\((?:r|tm)\)", "", name or "", flags=re.IGNORECASE))


def valid_temperature(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 < value <= 200


def gpu_temperature(temperatures, *names):
    keys = {temperature_device_name(name) for name in names if name}
    readings = [value for key in keys for value in temperatures.get(key, ())]
    return round(readings[0], 1) if len(readings) == 1 else (round(readings[0], 1) if readings else None)


def integrated_gpu_model(cpu):
    if not cpu:
        return None
    if re.search(r"\bPentium(?:\(R\))?\s+Gold\s+G6405T?\b", cpu, re.IGNORECASE):
        return "Intel UHD Graphics 610"
    if re.search(r"\b8745HS?\b", cpu, re.IGNORECASE):
        return "Radeon 780M"
    if re.search(r"\bRyzen\b", cpu, re.IGNORECASE):
        # Skip desktop F-series CPUs without integrated graphics.
        if re.search(r"\b\d{4}F\b", cpu, re.IGNORECASE):
            return None
        for pattern, model in AMD_IGPU_PATTERNS:
            if re.search(pattern, cpu, re.IGNORECASE):
                return model
    return None


def _pci_dev_id(device_id):
    match = re.search(r"DEV_([0-9A-F]{4})", (device_id or "").upper())
    return match[1] if match else ""


def _vram_total_mib(card, video_controllers):
    dev = (card.get("device") or "").upper()
    name = device_name(card.get("name"))
    for ctrl in video_controllers or ():
        ctrl_dev = (ctrl.get("device") or "").upper()
        ctrl_name = device_name(ctrl.get("name"))
        if (dev and ctrl_dev and dev == ctrl_dev) or (name and ctrl_name and name == ctrl_name):
            ram = ctrl.get("vram_bytes")
            if isinstance(ram, (int, float)) and ram > 0:
                return round(ram / 1048576)
    return None


def _is_intel_integrated(name, device, total_mib):
    if re.match(r"PCI\\VEN_8086&DEV_9BA8(?:&|$)", device):
        return True
    if INTEL_DISCRETE_RE.search(name):
        return False
    if INTEL_INTEGRATED_RE.search(name):
        return True
    if total_mib is not None and total_mib >= 2048:
        return False
    return True


def _is_amd_integrated(name, device, model_hint, total_mib):
    if AMD_DISCRETE_RE.search(name):
        return False
    dev_id = _pci_dev_id(device)
    if dev_id in AMD_APU_DEVICE_IDS:
        return True
    if AMD_INTEGRATED_NAME_RE.search(name):
        return True
    if model_hint and "radeon" in model_hint.casefold() and (total_mib is None or total_mib <= 2048):
        return True
    return False


def windows_classify_gpus(nvidia_gpus, identifiers, adapters, temperatures, video_controllers=None, igpu_hint=None):
    """Classify Windows display devices into dedicated GPUs (NVIDIA/AMD/Intel) and integrated GPU."""
    dedicated = []
    known_names = {device_name(gpu["name"]) for gpu in nvidia_gpus}

    igpu_candidates = []
    extra_dedicated = []

    for card in identifiers or ():
        raw_name = (card.get("name") or "").strip()
        device = (card.get("device") or "").upper()
        if not device.startswith("PCI\\") or not raw_name:
            continue
        clean_name = re.sub(r"\s*\((?:r|tm)\)", "", raw_name, flags=re.IGNORECASE).strip()
        total_mib = _vram_total_mib(card, video_controllers)

        if device.startswith("PCI\\VEN_10DE&"):
            if device_name(raw_name) not in known_names:
                extra_dedicated.append((raw_name, card, total_mib))
        elif device.startswith("PCI\\VEN_8086&"):
            if _is_intel_integrated(clean_name, device, total_mib):
                display = clean_name
                if re.match(r"PCI\\VEN_8086&DEV_9BA8(?:&|$)", device) or (
                    display.casefold() == "intel uhd graphics" and igpu_hint == "Intel UHD Graphics 610"
                ):
                    display = "Intel UHD Graphics 610"
                igpu_candidates.append((display, card))
            else:
                extra_dedicated.append((clean_name, card, total_mib))
        elif device.startswith("PCI\\VEN_1002&"):
            if _is_amd_integrated(clean_name, device, igpu_hint, total_mib):
                display = clean_name
                normalized = device_name(raw_name)
                if "780m" in normalized or (
                    igpu_hint == "Radeon 780M"
                    and (_pci_dev_id(device) == "15BF" or normalized in {"radeon(tm) graphics", "radeon graphics"})
                ):
                    display = "Radeon 780M"
                elif igpu_hint and normalized in {"radeon(tm) graphics", "radeon graphics"}:
                    display = igpu_hint
                igpu_candidates.append((display, card))
            else:
                extra_dedicated.append((clean_name, card, total_mib))

    # Build final dedicated GPU list (NVIDIA first, then fallback NVIDIA / AMD / Intel discrete)
    for gpu in nvidia_gpus:
        name = device_name(gpu["name"])
        matching = [c["luid"] for c in (identifiers or ()) if device_name(c.get("name")) == name and c.get("luid")]
        extra = adapters.get(matching[0], {}) if len(matching) == 1 else {}
        values = [v for v in (gpu.get("usage"), extra.get("usage")) if v is not None]
        used = extra.get("used") if extra.get("used") is not None else gpu.get("used")
        temp = gpu.get("temperature")
        if not valid_temperature(temp):
            temp = gpu_temperature(temperatures, gpu["name"])
        dedicated.append(dict(gpu, usage=max(values, default=None), used=used, temperature=temp))

    for display_name, card, total_mib in extra_dedicated:
        luid = card.get("luid")
        extra = adapters.get(luid, {}) if luid else {}
        dedicated.append(
            dict(
                name=display_name,
                usage=extra.get("usage"),
                used=extra.get("used"),
                total=total_mib,
                temperature=gpu_temperature(temperatures, display_name, card.get("name")),
                pcie_rx=None,
                pcie_tx=None,
            )
        )

    # Select integrated GPU
    igpu = None
    if igpu_candidates:
        selected = igpu_candidates
        if igpu_hint:
            exact = [c for c in igpu_candidates if c[0].casefold() == igpu_hint.casefold()]
            if exact:
                selected = exact
        name, card = selected[0]
        luid = card.get("luid")
        metrics = adapters.get(luid, {}) if luid else {}
        if not luid and len(identifiers or ()) == 1 and len(adapters) == 1:
            metrics = next(iter(adapters.values()))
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
    if not text:
        return None
    try:
        return int(text, 0)
    except ValueError:
        return None


def _hwmon_temp(path):
    raw = _sysfs_int(path)
    if raw is None:
        return None
    val = raw / 1000.0
    return round(val, 1) if valid_temperature(val) else None


def linux_detect_gpus(cpu_model_name="", nvidia_gpus=(), root=Path("/sys/class/drm")):
    """Discover AMD and Intel GPUs dynamically on Linux via /sys/class/drm."""
    igpu_hint = integrated_gpu_model(cpu_model_name)
    dedicated = list(nvidia_gpus)
    igpu = None

    if not root.is_dir():
        return dedicated, ({"name": igpu_hint} if igpu_hint else None)

    cards = sorted(
        (card / "device" for card in root.glob("card*") if re.fullmatch(r"card\d+", card.name)),
        key=lambda p: p.parent.name,
    )
    for device in cards:
        vendor = _sysfs_int(device / "vendor")
        dev_id = _sysfs_int(device / "device")
        if vendor not in {0x1002, 0x8086}:
            continue

        drivers = {"amdgpu"} if vendor == 0x1002 else {"i915", "xe"}
        temperature = None
        power_w = None
        fan_rpm = None
        hwmon_root = device / "hwmon"
        if hwmon_root.is_dir():
            for chip in hwmon_root.glob("hwmon*"):
                if _sysfs_text(chip / "name") not in drivers:
                    continue
                if temperature is None:
                    temperature = _hwmon_temp(chip / "temp1_input")
                raw_pwr = _sysfs_int(chip / "power1_average") or _sysfs_int(chip / "power1_input")
                if raw_pwr is not None and raw_pwr >= 0:
                    power_w = round(raw_pwr / 1_000_000.0, 1)
                raw_fan = _sysfs_int(chip / "fan1_input")
                if raw_fan is not None and raw_fan >= 0:
                    fan_rpm = raw_fan

        usage = _sysfs_int(device / "gpu_busy_percent")
        vram_used = _sysfs_int(device / "mem_info_vram_used")
        vram_total = _sysfs_int(device / "mem_info_vram_total")
        gtt_used = _sysfs_int(device / "mem_info_gtt_used")
        dev_hex = f"{dev_id:04X}" if dev_id is not None else ""

        if vendor == 0x1002:
            # Classify AMD APU vs discrete Radeon card
            is_apu = (
                dev_hex in AMD_APU_DEVICE_IDS
                or (vram_total is not None and vram_total <= 2 * 1024 * 1024 * 1024)
                or (vram_total is None and gtt_used is not None)
            )
            if is_apu:
                name = "Radeon 780M" if dev_hex == "15BF" else (igpu_hint or f"AMD Radeon iGPU ({dev_hex or 'APU'})")
                igpu = {
                    "name": name,
                    "usage": usage,
                    "temperature": temperature,
                    "gtt_bytes": gtt_used,
                    "dedicated_bytes": vram_used,
                    "power_w": power_w,
                }
            else:
                dedicated.append(
                    {
                        "name": f"AMD Radeon GPU ({dev_hex})" if dev_hex else "AMD Radeon GPU",
                        "usage": usage,
                        "used": round(vram_used / 1048576, 1) if vram_used is not None else None,
                        "total": round(vram_total / 1048576) if vram_total is not None else None,
                        "temperature": temperature,
                        "power_w": power_w,
                        "fan_rpm": fan_rpm,
                        "pcie_rx": None,
                        "pcie_tx": None,
                    }
                )
        elif vendor == 0x8086:
            # Intel Arc discrete GPUs typically expose dedicated VRAM or known DG2/BMG PCI IDs (0x56xx / 0xE2xx)
            is_discrete = (
                (dev_id is not None and ((dev_id & 0xFF00) in {0x5600, 0xE200}))
                or (vram_total is not None and vram_total >= 2 * 1024 * 1024 * 1024)
            )
            if is_discrete:
                dedicated.append(
                    {
                        "name": f"Intel Arc GPU ({dev_hex})" if dev_hex else "Intel Arc GPU",
                        "usage": usage,
                        "used": round(vram_used / 1048576, 1) if vram_used is not None else None,
                        "total": round(vram_total / 1048576) if vram_total is not None else None,
                        "temperature": temperature,
                        "power_w": power_w,
                        "fan_rpm": fan_rpm,
                        "pcie_rx": None,
                        "pcie_tx": None,
                    }
                )
            else:
                name = "Intel UHD Graphics 610" if dev_hex == "9BA8" else (igpu_hint or "Intel Integrated Graphics")
                igpu = {
                    "name": name,
                    "usage": usage,
                    "temperature": temperature,
                    "power_w": power_w,
                }

    return dedicated, igpu
