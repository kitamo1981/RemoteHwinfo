# Stan PC · RemoteHwinfo

Stan PC monitors computer performance over your local network. Run it on the computer you want to monitor and open the dashboard in a browser on any allowed device on the same subnet. The dashboard requires no access key.

## What the dashboard shows

- **Multi-PC Fleet View (`Wiele PC`):** monitor multiple computers running Stan PC simultaneously in one browser tab as compact motherboard modules (photorealistic miniature **CPU**, **RAM**, **GPU/iGPU**, and **SSD/NVMe** blocks connected by animated PCB data buses, progressive VRAM/RAM fill, dynamic core sparks, per-PC alert highlights, and 1-click **LAN Scan** discovery).
- CPU usage by core and thread, RAM usage, clocks, power draw, fan speeds, voltages, and temperatures from **HWiNFO64 Shared Memory**, **LibreHardwareMonitor / OpenHardwareMonitor**, or Linux `hwmon`.
- GPU and VRAM usage on NVIDIA, AMD Radeon, and Intel Arc cards, plus a combined **CPU + iGPU** view on supported Intel and AMD processors. Animated PCB traces show activity across the GPU, memory, and drives.
- Current read and write rates per physical drive, totals since Stan PC started, an estimated hourly write rate, and **SMART** disk health/temperature/wear readings. With built-in Windows ETW tracing (run `Uruchom-Admin.cmd`) or Linux `bpftrace`, each drive also shows separate Top 5 process rankings for reads and writes, both for the current session and for the last 60 minutes.
- Server-side metric history (`2 min` / `15 min` / `1 h`), configurable threshold alerts, and **CSV / JSON** telemetry export.
- Network download and upload rates and a sortable process list (CPU, RAM, Disk Write I/O, GPU, VRAM).
- The SSH terminal under **Sieć** (Network) enables itself when a TLS certificate and the local SSH host key are available. Click **Połącz** (Connect) to enter the monitored computer's SSH credentials. The terminal keeps the session alive across page reloads. See [Set up the SSH terminal](#set-up-the-ssh-terminal).

See [CHANGELOG.md](CHANGELOG.md) for full release notes.

## Screenshots

The dashboard displays sample data in these screenshots.

**Computer with a dedicated NVIDIA GPU**

![Stan PC dashboard with separate CPU, NVIDIA GPU, RAM, and SSD panels and a physical drives table](docs/screenshots/panel-nvidia.jpg)

**Computer with integrated graphics**

![Combined CPU and iGPU dashboard with active traces connecting to RAM and SSD](docs/screenshots/panel-igpu.jpg)

## Install on Windows 11

Install [Git for Windows](https://git-scm.com/download/win), then open PowerShell on the computer you want to monitor and run the following commands.

```powershell
cd $HOME
git clone https://github.com/kitamo1981/RemoteHwinfo.git
cd RemoteHwinfo
.\Instaluj.cmd
.\Uruchom.cmd
```

To enable per-physical-drive process Read/Write rankings (built-in Windows ETW) and full SMART reliability counters, start Stan PC with administrator privileges using `.\Uruchom-Admin.cmd`.

The installer sets up Python, prepares OpenSSH and HTTPS, and registers a Windows Task Scheduler task (`Stan PC`, `RunLevel: Highest`) so `.\Uruchom.cmd` and the tray **Uruchom ze startem systemu** autostart launch automatically with administrator privileges (enabling built-in Windows ETW per-drive process rankings and full SMART counters) **without repeated UAC prompts**. Approve the one-time administrator prompt during `.\Instaluj.cmd`. To remove the scheduled tasks later, run `powershell -ExecutionPolicy Bypass -File .\zadanie-admin.ps1 -Uninstall`.

## Install on Ubuntu or Debian

Run these commands on the computer you want to monitor. You can also run them over SSH. Replace `ip adress` with that computer's local IP address.

```bash
git clone https://github.com/kitamo1981/RemoteHwinfo.git
cd RemoteHwinfo
bash instaluj.sh --bind <ip adress>
bash uruchom.sh --bind <ip adress>
```

The startup script checks for and installs missing dependencies. If Git is missing, install it with `sudo apt install git`.

To start the monitor at boot and keep it running after you disconnect from SSH, stop the running instance and run the following command from the same directory. Use the same local IP address.

```bash
bash instaluj-usluge.sh <ip adress>
```

## Install on Synology NAS (DSM 7 `.spk` package)

Stan PC includes a native, zero-dependency Synology DSM 7 package (`arch="noarch"`, compatible with Intel/AMD x86_64 and ARM Synology NAS models). It uses DSM's built-in Python 3 without requiring `pip`, `psutil`, or Container Manager.

1. Build the `.spk` installer (or use the prebuilt `Stan-PC-Synology-DSM7.spk`):
   - **Windows:** `powershell -ExecutionPolicy Bypass -File .\synology\build-spk.ps1`
   - **Linux / macOS:** `bash synology/build-spk.sh`
2. Open DSM **Package Center** (*Centrum pakietów*) → **Manual Install** (*Instalacja ręczna*) and select `Stan-PC-Synology-DSM7.spk`.
3. Once installed and running, launch **Stan PC** from the DSM Main Menu (or open `http://<NAS-IP>:8780/`). The NAS will also appear automatically in **Wiele PC → Skanuj LAN** from any other computer running Stan PC.
4. Persistent settings (including `host_ip`, `viewer_ips`, alerts, and `fleet`) are stored in `/var/packages/StanPC/var/konfiguracja.json`. If DSM Firewall is enabled, allow the registered **Stan PC (TCP 8780)** rule for your LAN subnet.

## Open the dashboard and install updates

On another device, open the URL reported by the monitor, for example `http://192.168.1.35:8780/`. To restrict access to specific devices, list their IP addresses under `viewer_ips` in `konfiguracja.json`.

On Windows, Stan PC checks for updates at startup when run from a Git clone and offers to install the update and restart. On Linux, run `git pull --ff-only && bash instaluj.sh && sudo systemctl restart stan-pc` from the directory of a systemd installation. See the [full setup guide (Polish)](START.md) for configuration, temperature readings, disk event tracing, and the systemd service.

## Set up the SSH terminal

A standard installation prepares OpenSSH and generates a local HTTPS certificate if one is needed. The service installer on Ubuntu or Debian performs the same setup. Existing custom SSH settings and certificates are preserved.

For a new local certificate, securely copy only the public `tls/root-ca.cer` from the monitored computer to each device that will open the dashboard. Import it as a trusted root on that device. The Windows host installer imports its own root into the installing user's trust store. Windows clients can use the following command after copying the certificate:

```powershell
certutil -user -addstore Root .\root-ca.cer
```

Open the HTTPS address reported by the monitor, expand **Sieć → Terminal SSH** (Network → SSH Terminal), and click **Połącz** (Connect). Sign in with an account that can already authenticate to the monitored computer's OpenSSH server using a password.

### Install from the Windows viewer

For an Ubuntu or Debian host with OpenSSH, run the terminal installer from the Windows 11 PC you use to view the dashboard. Use an SSH account with sudo access and replace the example IP with the host's LAN address.

```powershell
.\Konfiguruj-Terminal-SSH.cmd -Address <ip adress>
```

The installer asks for the SSH username, uses WinGet or a verified portable copy of mkcert when needed, and creates a certificate trusted on the Windows PC. It uses SSH to install or update RemoteHwinfo under `~/RemoteHwinfo`, copy the certificate and key, and start `stan-pc.service`. It opens the dashboard after verifying HTTPS and the terminal. For an existing checkout in a different directory, pass `-RemoteDirectory` with its path on Ubuntu.

If setup completed on Ubuntu and the final check failed, use `-VerifyOnly` to check and open the existing dashboard.

Reloading the page resumes an active terminal session in the same browser.

Use the [manual setup guide (Polish)](START.md#terminal-ssh-pod-sekcją-sieć) for other host and client combinations, certificate replacement, and custom SSH settings.
