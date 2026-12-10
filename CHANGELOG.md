# Historia zmian · RemoteHwinfo

## RemoteHwinfo-v2.3.0 (`v2.3.0`) — 2026-12-11

### Aplikacja instalacyjna dla Synology DSM 7 (`.spk`)
- **Natywny pakiet Synology DSM 7 (`synology/`, `Stan-PC-Synology-DSM7.spk`):**
  - Uniwersalna paczka `arch="noarch"` (działa na wszystkich modelach Synology NAS: x86_64 Intel/AMD oraz ARM64/ARM32) do instalacji przez **Centrum pakietów → Instalacja ręczna**.
  - Pełna integracja z DSM 7: nieuprzywilejowane konto pakietu (`conf/privilege`), rejestracja portu TCP 8780 w Zaporze DSM (`conf/resource` + `port_conf/stan-pc.sc`), skrót z dedykowaną ikoną (64×64 i 256×256) w Menu Głównym DSM (`ui/config`), zachowywanie konfiguracji w `/var/packages/StanPC/var/konfiguracja.json` podczas aktualizacji oraz podgląd dziennika w Centrum pakietów.
  - Skrypty budujące `synology/build-spk.ps1` (Windows, deterministyczny writer POSIX `ustar`) oraz `synology/build-spk.sh` (Linux/macOS).
- **Tryb bez zewnętrznych zależności na Linuksie/DSM (`linux_psutil.py`):**
  - Wbudowany czysty backend Python (`/proc` + `/sys`) przejmujący metryki CPU, RAM, dysków, wolumenów, sieci i procesów, gdy na systemie (np. wbudowany Python 3.8 w DSM 7) brak biblioteki `psutil`.
  - Pełna zgodność z Pythonem 3.8+, odczyt modelu NAS (`/etc.defaults/synoinfo.conf`), fallback temperatur `/sys/class/thermal/thermal_zone*`, flagi `--auto-bind` (wybór głównej karty LAN z pominięciem mostków Docker) i `--port`, oraz akceptacja lokalnej nazwy hosta NAS w nagłówku `Host`.

## RemoteHwinfo-v2.2.0 (`v2.2.0`) — 2026-12-08

### Optymalizacja i skrócenie kodu (~1800 linii mniej)
- **Backend Python (`fleet.py`, `sensors.py`, `gpu_detect.py`, `history_alerts.py`, `monitor.py`):**
  - Stała pula wątków `ThreadPoolExecutor` oraz współdzielony kontekst TLS w `FleetManager` (z czystym zamykaniem w `DashboardServer.server_close()`).
  - Jednorazowe buforowanie `kernel32` (HWiNFO64 shared memory) oraz ścieżki `smartctl` + prekompilowane wyrażenia regularne w `sensors.py` i `gpu_detect.py`.
  - Wspólne helpery JSON (`send_json`, `read_json_body`, `_read_config_dict`) w `monitor.py` i ujednolicone szablony w `history_alerts.py` oraz `fleet.py`.
- **Frontend JS i CSS (`fleet.js`, `fleet.css`, `app.js`, `app.css`):**
  - Buforowanie zapisów zmiennych CSS (`WeakMap` `setVar`) oraz sygnatur mini-wykresu SSD w `fleet.js` — eliminuje zbędne przeliczanie stylów i przerysowywanie `<canvas>` co 2 s.
  - Automatyczne wstrzymywanie odpytywania `/api/status` widoku pojedynczego PC podczas pracy w zakładce **Wiele PC** (z natychmiastowym wznowieniem po powrocie do **Pojedynczy PC**).
  - Znaczne skrócenie i konsolidacja `fleet.css`, `fleet.js` oraz `app.css` bez zmian wizualnych i z zachowaniem pełnej zgodności z `audyt-animacji.cjs`.

## RemoteHwinfo-v2.1.2 (`v2.1.2`) — 2026-12-08

### Poprawki
- Naprawiono błąd uruchamiania **`Nieznane pola wpisu floty: id`** występujący po zapisaniu co najmniej jednego komputera w polu `fleet` pliku `konfiguracja.json` (`validate_fleet_config` w `fleet.py` jest teraz idempotentne i akceptuje już znormalizowane wpisy z polem `id`).

## RemoteHwinfo-v2.1.1 (`v2.1.1`) — 2026-12-08

### Ulepszenia widoku wielu komputerów (`Wiele PC`)
- **Obsługa 2 kart graficznych (iGPU + dedykowane GPU):**
  - Gdy komputer ma iGPU oraz zewnętrzną kartę GPU, moduł **CPU + iGPU** wyświetla procesor z podzielonym na pół rdzeniem (lewa strona: fioletowe rdzenie CPU z iskierkami, prawa strona: miętowe rdzenie iGPU z iskierkami + odczyty `%`, temperatury i współdzielonej pamięci), natomiast moduł **GPU** prezentuje wyłącznie zewnętrzną kartę graficzną na całej swojej szerokości.
  - Gdy komputer ma wyłącznie **iGPU** (bez zewnętrznej karty), moduł zewnętrznego GPU jest ukryty (wraz ze ścieżkami PCIe), a powiększony blok **CPU + iGPU** zajmuje całą lewą stronę płyty głównej.
- **Znacznie powiększone grafiki wszystkich podzespołów:** przeniesiono kompaktowe etykiety i metryki nad/pod fotorealistyczne wizualizacje — pełnoszerokościowa karta GPU (`desktop-gpu.png`), pełnoszerokościowy poziomy dysk M.2 NVMe (`storage-board.png` z 4 kośćmi NAND i poziomymi impulsami R/W), powiększony procesor (`cpu-package.png`) i większe kości RAM (`hardware-atlas.png`).
- Poprawiono odczyt nazwy iGPU z pola `name` w `fleet.py`.

## RemoteHwinfo-v2.1.0 (`v2.1.0`) — 2026-12-08

### Nowe funkcje
- **Widok wielu komputerów (`fleet.py`, `fleet.js`, `fleet.css`):**
  - Przełącznik **Pojedynczy PC** / **Wiele PC** w górnym pasku oraz wybór gęstości siatki (`2 kol.` / `3 kol.` / `Auto`).
  - Kompaktowe moduły komputerów w estetyce płyty głównej z fotorealistycznymi miniaturami podzespołów (`cpu-package.png`, `cpu-wafer.png`, `desktop-gpu.png`, `hardware-atlas.png`, `storage-board.png`, `pcb-texture.png`) podzielonymi na **CPU**, **RAM**, **GPU/iGPU** i **SSD/NVMe**.
  - **Animowany ruch danych i iskierki rdzeni:** wieloliniowe ścieżki PCB (SVG) łączące `CPU ↔ RAM`, `CPU ↔ GPU`, `CPU ↔ SSD` i `GPU ↔ RAM` z prędkością i jasnością impulsów zależną od obciążenia/transferu, stopniowe zapełnianie kości VRAM i RAM, rozświetlanie rdzeni CPU/GPU z dynamicznymi iskierkami wewnątrz (zarówno w widoku wielu PC, jak i w widoku pojedynczego PC) oraz zbiorcza magistrala sieciowa łącząca komputery z górnym paskiem.
  - **Agregator po stronie serwera (`/api/fleet`, `/api/fleet/hosts`, `/api/fleet/discover`):** odpytywanie dodanych komputerów LAN po HTTPS/HTTP z zapisem listy w `konfiguracja.json` (pole `fleet`) oraz jednoklikowe **Skanowanie LAN** wykrywające aktywne serwery Stan PC w lokalnej podsieci.

## RemoteHwinfo-v2.0.2 (`v2.0.2`) — 2026-12-06

### Nowe funkcje
- **Automatyczne uruchamianie jako administrator bez okna UAC (`zadanie-admin.ps1`):**
  - `Instaluj.cmd` rejestruje jednorazowo zadanie w Harmonogramie Zadań Windows (`Stan PC`, `RunLevel: Highest`, `Interactive`) z uprawnieniem uruchomienia dla bieżącego użytkownika.
  - Zwykłe kliknięcie `Uruchom.cmd` automatycznie uruchamia Stan PC przez Harmonogram Zadań z pełnymi uprawnieniami administratora (ETW per SSD + pełny SMART) bez każdorazowego potwierdzania UAC.
  - Opcja **Uruchom ze startem systemu** w zasobniku (`windows_tray.py`) rejestruje zadanie `Stan PC Autostart` (również z najwyższymi uprawnieniami bez UAC).
  - Usunięcie zadań w dowolnym momencie: `powershell -ExecutionPolicy Bypass -File .\zadanie-admin.ps1 -Uninstall`.

## RemoteHwinfo-v2.0.1 (`v2.0.1`) — 2026-12-06

### Nowe funkcje i poprawki
- **Wbudowany tracer I/O dysków dla Windows (`windows_etw.py` + `Uruchom-Admin.cmd`):** natywny odczyt zdarzeń jądra ETW (`DiskIo`) bezpośrednio w Pythonie bez konieczności instalowania .NET 8 SDK i budowania `DiskTrace.exe` — zapewnia rankingi Top 5 odczytu/zapisu dla każdego fizycznego SSD/HDD osobno po uruchomieniu przez `Uruchom-Admin.cmd`.
- Wyraźniejsze komunikaty diagnostyczne w sekcji rankingów dyskowych (informacja o wymaganych uprawnieniach administratora / `bpftrace`).
- Zaktualizowany opis funkcji i uruchamiania w `README.md`.

## RemoteHwinfo-v2 (`v2.0.0`) — 2026-12-05

### Nowe funkcje
- **Rozszerzone sensory (`sensors.py`):** odczyt pamięci współdzielonej **HWiNFO64** (`Global\HWiNFO_SENS_SM2`), rozszerzone sensory WMI z **LibreHardwareMonitor** / **OpenHardwareMonitor** (temperatury, zegary MHz/GHz, pobór mocy W, wentylatory RPM, napięcia V), rozszerzone metryki `nvidia-smi`, odczyty Linux `hwmon` oraz nowa sekcja **Sensory** w panelu WWW.
- **Szersze wykrywanie GPU/iGPU (`gpu_detect.py`):** uogólnione wykrywanie układów iGPU (Intel UHD/HD/Iris Xe/Arc, AMD Radeon 610M–890M/Vega/APU) oraz dedykowanych kart **AMD Radeon RX/Pro** i **Intel Arc** na Windowsie i Linuksie.
- **Trwały worker telemetrii Windows (`windows_worker.py`):** jeden stały proces `powershell.exe` (`-EncodedCommand`) zastępujący uruchamianie nowego procesu co 4 sekundy.
- **Historia serwerowa, alerty progowe i eksport (`history_alerts.py`):** bufor 1-godzinny po stronie serwera, przełącznik zakresu wykresów (`2 min` / `15 min` / `1 godz.`), eksport **CSV** i **JSON** (`/api/export`), konfigurowalne progi alertów w `konfiguracja.json` i w panelu WWW (`/api/alerts/config`).
- **Rozbudowana tabela procesów i SMART dysków:** dodatkowe sortowalne kolumny **Zapis I/O**, **GPU** i **VRAM** w tabeli procesów oraz podgląd statusu **SMART** dysków (Windows `Get-PhysicalDisk` / `Get-StorageReliabilityCounter`, Linux `sysfs` / `smartctl`).
- **Wbudowany tracer I/O dysków dla Windows (`windows_etw.py` + `Uruchom-Admin.cmd`):** natywny odczyt zdarzeń jądra ETW (`DiskIo`) bezpośrednio w Pythonie bez konieczności instalowania .NET 8 SDK i budowania `DiskTrace.exe` — zapewnia rankingi Top 5 odczytu/zapisu dla każdego fizycznego SSD/HDD osobno (wymaga uruchomienia jako administrator przez `Uruchom-Admin.cmd`).
- **Testy jednostkowe (`tests/test_extensions.py`):** zestaw testów dla parsera HWiNFO, wykrywania GPU, historii, alertów, ETW i SMART.

### Poprawki
- Naprawiono przekazywanie cudzysłowów do `python -c` w `instaluj-host-ssh.ps1` pod Windows PowerShell 5.1 (usuwa błąd `SyntaxError` przy sprawdzaniu nasłuchu OpenSSH na `127.0.0.1:22`).
