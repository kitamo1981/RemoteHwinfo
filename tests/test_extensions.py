"""Unit tests for RemoteHwinfo extensions: sensors, gpu_detect, history_alerts, windows_worker, and config."""
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import disk_trace
import fleet
import gpu_detect
import history_alerts
import sensors
import windows_etw
import windows_worker


def _make_hwinfo_buffer():
    sensor_specs = [
        (1, 0, b"CPU [#0]: AMD Ryzen 7 8745HS", b""),
        (2, 0, b"GPU [#0]: NVIDIA GeForce RTX 4070", b""),
        (3, 0, b"Motherboard", b""),
    ]
    reading_specs = [
        (sensors.READING_TEMP, 0, 1, b"CPU (Tctl/Tdie)", b"", b"C", 72.5),
        (sensors.READING_CLOCK, 0, 2, b"Core 0 Clock", b"", b"MHz", 4850.0),
        (sensors.READING_POWER, 0, 3, b"CPU Package Power", b"", b"W", 54.2),
        (sensors.READING_VOLT, 0, 4, b"Core VID", b"", b"V", 1.215),
        (sensors.READING_TEMP, 1, 5, b"GPU Temperature", b"", b"C", 61.0),
        (sensors.READING_CLOCK, 1, 6, b"GPU Clock", b"", b"MHz", 2475.0),
        (sensors.READING_POWER, 1, 7, b"GPU Power", b"", b"W", 142.3),
        (sensors.READING_FAN, 1, 8, b"GPU Fan 1", b"", b"RPM", 1650.0),
        (sensors.READING_FAN, 2, 9, b"System Fan 1", b"", b"RPM", 1120.0),
        (sensors.READING_TEMP, 2, 10, b"VRM MOS", b"", b"C", 51.4),
    ]
    sensor_offset = sensors.HWINFO_HEADER_SIZE
    sensor_size = sensors.HWINFO_SENSOR_MIN_SIZE
    reading_offset = sensor_offset + len(sensor_specs) * sensor_size
    reading_size = sensors.HWINFO_READING_MIN_SIZE

    buf = bytearray()
    buf += struct.pack(
        sensors.HWINFO_HEADER_FMT,
        sensors.HWINFO_SIGNATURE,
        1,
        1,
        1700000000,
        sensor_offset,
        sensor_size,
        len(sensor_specs),
        reading_offset,
        reading_size,
        len(reading_specs),
    )
    for sid, inst, orig, user in sensor_specs:
        buf += struct.pack(sensors.HWINFO_SENSOR_FMT, sid, inst, orig, user)
    for rtype, sidx, rid, orig, user, unit, val in reading_specs:
        buf += struct.pack(sensors.HWINFO_READING_FMT, rtype, sidx, rid, orig, user, unit, val, val, val, val)
    return bytes(buf)


class SensorsTests(unittest.TestCase):
    def test_parse_hwinfo_buffer(self):
        parsed = sensors.parse_hwinfo_buffer(_make_hwinfo_buffer())
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["source"], "HWiNFO")
        self.assertEqual(parsed["cpu"]["temperature"], 72.5)
        self.assertEqual(parsed["cpu"]["clock_mhz"], 4850.0)
        self.assertEqual(parsed["cpu"]["power_w"], 54.2)
        self.assertEqual(parsed["cpu"]["voltage_v"], 1.215)
        self.assertEqual(parsed["gpu"]["clock_mhz"], 2475.0)
        self.assertEqual(parsed["gpu"]["power_w"], 142.3)
        self.assertEqual(parsed["gpu"]["fan_rpm"], 1650)
        self.assertEqual(len(parsed["fans"]), 2)
        self.assertIn("geforce rtx 4070", parsed["gpu_temperatures"])

    def test_parse_wmi_sensors(self):
        counters = {
            "sensor_source": "LibreHardwareMonitor",
            "hardware": [
                {"Identifier": "/amdcpu/0", "Name": "AMD Ryzen 7"},
                {"Identifier": "/gpu-amd/0", "Name": "AMD Radeon RX 7800 XT"},
            ],
            "sensors": [
                {"Name": "Core (Tctl/Tdie)", "Parent": "/amdcpu/0", "SensorType": "Temperature", "Value": 68.2},
                {"Name": "Core #1", "Parent": "/amdcpu/0", "SensorType": "Clock", "Value": 5100.0},
                {"Name": "Package", "Parent": "/amdcpu/0", "SensorType": "Power", "Value": 63.5},
                {"Name": "GPU Core", "Parent": "/gpu-amd/0", "SensorType": "Temperature", "Value": 59.0},
                {"Name": "GPU Fan", "Parent": "/gpu-amd/0", "SensorType": "Fan", "Value": 1400},
            ],
        }
        parsed = sensors.parse_wmi_sensors(counters)
        self.assertEqual(parsed["cpu"]["temperature"], 68.2)
        self.assertEqual(parsed["cpu"]["clock_mhz"], 5100.0)
        self.assertEqual(parsed["cpu"]["power_w"], 63.5)
        self.assertEqual(parsed["gpu"]["fan_rpm"], 1400)
        self.assertIn("radeon rx 7800 xt", parsed["gpu_temperatures"])

    def test_linux_hwmon_and_disk_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hwmon"
            chip = root / "hwmon0"
            chip.mkdir(parents=True)
            (chip / "name").write_text("nct6775\n", encoding="utf-8")
            (chip / "fan1_input").write_text("1250\n", encoding="utf-8")
            (chip / "fan1_label").write_text("CPU Fan\n", encoding="utf-8")
            (chip / "power1_average").write_text("45500000\n", encoding="utf-8")
            (chip / "temp1_input").write_text("42000\n", encoding="utf-8")

            parsed = sensors.read_linux_sensors(root)
            self.assertEqual(parsed["fans"][0], {"name": "CPU Fan", "rpm": 1250})
            self.assertEqual(parsed["power"][0]["value"], 45.5)
            self.assertEqual(parsed["temperatures"][0]["value"], 42.0)

            block_root = Path(tmp) / "block"
            nvme = block_root / "nvme0n1"
            (nvme / "queue").mkdir(parents=True)
            (nvme / "device" / "hwmon" / "hwmon1").mkdir(parents=True)
            (nvme / "queue" / "rotational").write_text("0\n", encoding="utf-8")
            (nvme / "size").write_text("1953525168\n", encoding="utf-8")
            (nvme / "device" / "hwmon" / "hwmon1" / "temp1_input").write_text("39000\n", encoding="utf-8")

            health = sensors.read_linux_disk_health(["nvme0n1"], block_root=block_root)
            self.assertEqual(health["nvme0n1"]["media_type"], "SSD")
            self.assertEqual(health["nvme0n1"]["bus_type"], "NVMe")
            self.assertEqual(health["nvme0n1"]["temperature"], 39.0)


class GpuDetectTests(unittest.TestCase):
    def test_integrated_gpu_model_heuristics(self):
        self.assertEqual(gpu_detect.integrated_gpu_model("Intel(R) Pentium(R) Gold G6405T CPU"), "Intel UHD Graphics 610")
        self.assertEqual(gpu_detect.integrated_gpu_model("AMD Ryzen 7 8745HS"), "Radeon 780M")
        self.assertEqual(gpu_detect.integrated_gpu_model("AMD Ryzen AI 9 HX 370"), "Radeon 890M")
        self.assertIsNone(gpu_detect.integrated_gpu_model("AMD Ryzen 5 7500F 6-Core Processor"))

    def test_windows_classify_amd_discrete_and_intel_igpu(self):
        identifiers = [
            {"name": "Intel(R) UHD Graphics 770", "device": r"PCI\VEN_8086&DEV_A780&SUBSYS_0000", "luid": "0000000000010001"},
            {"name": "AMD Radeon RX 7800 XT", "device": r"PCI\VEN_1002&DEV_747E&SUBSYS_0000", "luid": "0000000000020002"},
        ]
        adapters = {
            "0000000000010001": {"usage": 12.0, "shared_bytes": 512 * 1048576},
            "0000000000020002": {"usage": 64.5, "used": 4096.0},
        }
        controllers = [
            {"name": "AMD Radeon RX 7800 XT", "device": r"PCI\VEN_1002&DEV_747E&SUBSYS_0000", "vram_bytes": 16 * 1024 * 1048576},
        ]
        temps = {"radeon rx 7800 xt": [62.0]}
        gpus, igpu = gpu_detect.windows_classify_gpus([], identifiers, adapters, temps, video_controllers=controllers)
        self.assertEqual(len(gpus), 1)
        self.assertEqual(gpus[0]["name"], "AMD Radeon RX 7800 XT")
        self.assertEqual(gpus[0]["usage"], 64.5)
        self.assertEqual(gpus[0]["total"], 16384)
        self.assertEqual(gpus[0]["temperature"], 62.0)
        self.assertIsNotNone(igpu)
        self.assertEqual(igpu["name"], "Intel UHD Graphics 770")

    def test_linux_detect_gpus(self):
        with tempfile.TemporaryDirectory() as tmp:
            drm = Path(tmp) / "drm"
            dev = drm / "card0" / "device"
            hw = dev / "hwmon" / "hwmon0"
            hw.mkdir(parents=True)
            (dev / "vendor").write_text("0x1002\n", encoding="utf-8")
            (dev / "device").write_text("0x747e\n", encoding="utf-8")
            (dev / "gpu_busy_percent").write_text("47\n", encoding="utf-8")
            (dev / "mem_info_vram_used").write_text(str(2048 * 1048576), encoding="utf-8")
            (dev / "mem_info_vram_total").write_text(str(16384 * 1048576), encoding="utf-8")
            (hw / "name").write_text("amdgpu\n", encoding="utf-8")
            (hw / "temp1_input").write_text("58000\n", encoding="utf-8")
            (hw / "power1_average").write_text("120500000\n", encoding="utf-8")

            gpus, igpu = gpu_detect.linux_detect_gpus("", (), root=drm)
            self.assertEqual(len(gpus), 1)
            self.assertEqual(gpus[0]["usage"], 47)
            self.assertEqual(gpus[0]["temperature"], 58.0)
            self.assertEqual(gpus[0]["power_w"], 120.5)
            self.assertIsNone(igpu)


class HistoryAndAlertsTests(unittest.TestCase):
    def test_history_ring_buffer_and_exports(self):
        hist = history_alerts.MetricHistory(max_seconds=3600)
        base_ms = 1_700_000_000_000
        for i in range(500):
            hist.record({
                "sampled_at": base_ms + i * 2000,
                "cpu": 10 + (i % 50),
                "cpu_temperature": 55.0,
                "ram": {"percent": 42.5},
                "gpus": [{"usage": 30, "temperature": 50}],
                "network": [1000 * i, 500 * i],
                "disk": [2048, 4096],
            })
        short = hist.query(120)
        self.assertTrue(55 <= len(short) <= 65)
        full = hist.query(3600, max_points=100)
        self.assertLessEqual(len(full), 102)
        self.assertEqual(full[-1]["t"], base_ms + 499 * 2000)

        csv_text = hist.export_csv(120).decode("utf-8")
        self.assertTrue(csv_text.startswith("sampled_at,iso_time,cpu,"))
        json_obj = json.loads(hist.export_json(120, host="TEST-PC").decode("utf-8"))
        self.assertEqual(json_obj["host"], "TEST-PC")
        self.assertGreater(json_obj["count"], 50)

    def test_alert_engine_thresholds_and_smart(self):
        engine = history_alerts.AlertEngine({"cpu_temp_warn": 80, "cpu_temp_crit": 90, "ram_percent_warn": 85})
        alerts, log = engine.evaluate({
            "sampled_at": 1_700_000_000_000,
            "cpu_temperature": 92.4,
            "ram": {"percent": 88.0},
            "gpus": [{"name": "RTX 4070", "temperature": 86.0}],
            "volumes": [{"name": "C:\\", "used": 95, "total": 100}],
            "drives": [{"name": "PhysicalDrive0", "model": "NVMe 0", "smart": {"health": "Warning", "temperature": 65}}],
        })
        ids = {a["id"]: a["level"] for a in alerts}
        self.assertEqual(ids["cpu-temp"], "critical")
        self.assertEqual(ids["ram-usage"], "warning")
        self.assertEqual(ids["gpu-temp-0"], "warning")
        self.assertEqual(ids["vol-C:\\"], "warning")
        self.assertEqual(ids["disk-health-PhysicalDrive0"], "critical")
        self.assertEqual(ids["disk-temp-PhysicalDrive0"], "warning")
        self.assertEqual(len(log), 6)

    def test_smart_payload_normalization(self):
        normalized = windows_worker.parse_smart_payload({
            "smart": [{"device_id": "0", "health": "Healthy", "temperature": 37, "wear": 3}]
        })
        self.assertIn("PhysicalDrive0", normalized)
        self.assertEqual(normalized["PhysicalDrive0"]["health"], "Healthy")
        self.assertEqual(normalized["PhysicalDrive0"]["temperature"], 37)

    def test_windows_etw_event_parsers_and_per_disk_ranking(self):
        # DiskIo_TypeGroup1 v3 (64-bit): DiskNumber=1, IrpFlags=0, TransferSize=65536,
        # Reserved=0, ByteOffset=0, FileObject=0, Irp=0, HighResResponseTime=0, IssuingThreadId=777
        raw64 = struct.pack("<IIIIqQQQI", 1, 0, 65536, 0, 4096, 0, 0, 120, 777)
        parsed = windows_etw.parse_disk_io_event(raw64, version=3, flags=windows_etw.EVENT_HEADER_FLAG_64_BIT_HEADER, header_pid=0xFFFFFFFF)
        self.assertEqual(parsed, (1, 65536, 777, None))

        # Thread_TypeGroup1: ProcessId=4321, TThreadId=777
        self.assertEqual(windows_etw.parse_thread_event(struct.pack("<II", 4321, 777)), (4321, 777))

        tracer = disk_trace.DiskProcessTrace(ROOT)
        tracer.windows = True
        tracer.consume([
            {"disk": "PhysicalDrive1", "pid": 4321, "start": 100, "name": "chrome.exe", "read": 1048576, "write": 524288},
            {"disk": "PhysicalDrive2", "pid": 888, "start": 200, "name": "backup.exe", "read": 0, "write": 2097152},
        ])
        snap = tracer.snapshot(["PhysicalDrive1", "PhysicalDrive2"], now=1000.0)
        self.assertTrue(snap["active"])
        self.assertEqual(snap["drives"]["PhysicalDrive1"]["session"]["read"][0]["name"], "chrome.exe")
        self.assertEqual(snap["drives"]["PhysicalDrive1"]["session"]["write"][0]["value"], 524288)
        self.assertEqual(snap["drives"]["PhysicalDrive2"]["session"]["write"][0]["name"], "backup.exe")


class FleetTests(unittest.TestCase):
    def test_validate_fleet_config_and_reject_public_ips(self):
        peers = fleet.validate_fleet_config([
            "192.168.1.15",
            "192.168.1.15:8780",
            {"address": "10.0.0.20", "port": 8781, "label": "SERWER-NAS"},
        ])
        # Must be idempotent when passed already-normalized peers (containing 'id')
        self.assertEqual(fleet.validate_fleet_config(peers), peers)
        self.assertEqual(len(peers), 2)
        self.assertEqual(peers[0]["id"], "192.168.1.15:8780")
        self.assertEqual(peers[1]["label"], "SERWER-NAS")
        self.assertEqual(peers[1]["port"], 8781)

        with self.assertRaises(ValueError):
            fleet.validate_fleet_config(["8.8.8.8"])
        with self.assertRaises(ValueError):
            fleet.validate_fleet_config(["192.168.1.15:99999"])

    def test_summarize_snapshot_and_fleet_manager(self):
        sample_snapshot = {
            "host": "STACJA-ROB",
            "uptime": 7200,
            "sampled_at": 1_700_000_000_000,
            "cpu": 68.4,
            "cpu_model": "AMD Ryzen 7 7800X3D",
            "cpu_temperature": 69.0,
            "physical_cores": [55, 70, 62, 80, 48, 72, 65, 90],
            "sensors": {"cpu": {"power_w": 92.1, "clock_mhz": 4950}},
            "ram": {"used": 21_260_088_115, "total": 34_359_738_368, "percent": 61.9},
            "gpus": [{
                "name": "NVIDIA GeForce RTX 4070",
                "usage": 84,
                "used": 8600,
                "total": 12288,
                "temperature": 71,
                "pcie_rx": 120_000_000,
                "pcie_tx": 24_000_000,
            }],
            "igpu": {"name": "Radeon 780M", "usage": 18, "temperature": 54, "shared_bytes": 1_073_741_824},
            "drives": [{
                "name": "PhysicalDrive0",
                "model": "NVMe 1TB",
                "rates": [440_401_920, 193_986_560],
                "smart": {"health": "Healthy", "temperature": 44, "wear": 4},
            }],
            "network": [1_500_000, 300_000],
            "interface": "Ethernet",
            "alerts": [{"id": "disk-temp-0", "level": "warning", "title": "SSD 62°C", "detail": "Wysoka temperatura"}],
        }
        summary = fleet.summarize_snapshot(
            sample_snapshot,
            {"id": "192.168.1.10:8780", "address": "192.168.1.10", "port": 8780},
            local=True,
            scheme="https",
            latency_ms=0,
        )
        self.assertTrue(summary["online"])
        self.assertEqual(summary["cpu"]["percent"], 68.4)
        self.assertEqual(summary["cpu"]["power_w"], 92.1)
        self.assertEqual(len(summary["cpu"]["cores"]), 8)
        self.assertEqual(summary["igpu"]["model"], "Radeon 780M")
        self.assertEqual(summary["igpu"]["temperature"], 54.0)
        self.assertEqual(summary["gpu"]["usage"], 84.0)
        self.assertAlmostEqual(summary["gpu"]["vram_percent"], 70.0, delta=0.2)
        self.assertEqual(summary["ssd"]["max_temp"], 44.0)
        self.assertEqual(summary["alerts"][0]["message"], "SSD 62°C")

        class FakeMonitor:
            snapshot = sample_snapshot

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "konfiguracja.json"
            cfg.write_text('{"host_ip": "192.168.1.10", "viewer_ips": []}\n', encoding="utf-8")
            import ipaddress
            mgr = fleet.FleetManager(
                "192.168.1.10", 8780, ipaddress.IPv4Network("192.168.1.0/24"),
                FakeMonitor(), cfg, local_scheme_fn=lambda: "https",
            )
            mgr.add_peer("192.168.1.15", 8780, "MINI-PC")
            saved = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(len(saved["fleet"]), 1)
            self.assertEqual(saved["fleet"][0]["address"], "192.168.1.15")
            with self.assertRaises(ValueError):
                mgr.add_peer("192.168.1.10", 8780)
            self.assertTrue(mgr.remove_peer("192.168.1.15:8780"))
            saved_after = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(saved_after["fleet"], [])


class SynologyPackageTests(unittest.TestCase):
    def test_synology_spk_templates_and_fallback_module(self):
        import linux_psutil

        self.assertEqual(linux_psutil._prefix_to_netmask(24), "255.255.255.0")
        self.assertEqual(linux_psutil._prefix_to_netmask(16), "255.255.0.0")
        self.assertGreaterEqual(linux_psutil.cpu_count(), 1)

        syno = ROOT / "synology"
        priv = json.loads((syno / "conf" / "privilege").read_text(encoding="utf-8"))
        self.assertEqual(priv["defaults"]["run-as"], "package")
        res = json.loads((syno / "conf" / "resource").read_text(encoding="utf-8"))
        self.assertEqual(res["port-config"]["protocol-file"], "port_conf/stan-pc.sc")
        ui_cfg = json.loads((syno / "ui" / "config").read_text(encoding="utf-8"))
        self.assertIn("SYNO.SDS.StanPC", ui_cfg[".url"])
        for script_name in ("preinst", "postinst", "preuninst", "postuninst", "preupgrade", "postupgrade", "start-stop-status"):
            script = syno / "scripts" / script_name
            self.assertTrue(script.is_file(), f"Missing {script_name}")
            self.assertTrue(script.read_text(encoding="utf-8").startswith("#!/bin/sh"))



if __name__ == "__main__":
    unittest.main()
