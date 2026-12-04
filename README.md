# Stan PC · RemoteHwinfo

Stan PC to monitor wydajności komputerów w sieci lokalnej. Uruchom go na komputerze, który chcesz monitorować, a panel otwórz w przeglądarce na dowolnym dozwolonym urządzeniu w tej samej podsieci. Panel nie wymaga klucza dostępu.

## Co pokazuje panel

- Obciążenie procesora i poszczególnych rdzeni oraz wątków, użycie pamięci RAM i temperatury, jeśli system udostępnia czujniki.
- Użycie obsługiwanej karty NVIDIA i jej VRAM, a na wybranych procesorach osobny widok **CPU + iGPU**. Animowane ścieżki ilustrują aktywność karty, pamięci i dysków.
- Bieżący odczyt i zapis każdego dysku, sumy od uruchomienia Stan PC oraz średnią zapisu przeliczoną na godzinę. Po włączeniu pomiaru zdarzeń dyskowych panel pokazuje też osobne Top 5 procesów odczytu i zapisu dla każdego dysku, dla sesji i ostatnich 60 minut.
- Pobieranie i wysyłanie danych sieciowych oraz listę procesów. Dostępność rankingów GPU i VRAM zależy od systemu i sterownika.

## Zrzuty ekranu

Zrzuty aktualnego panelu z przykładowymi danymi.

**Komputer z osobną kartą NVIDIA**

![Panel Stan PC z osobnymi kartami CPU, NVIDIA, RAM i SSD oraz tabelą dysków fizycznych](docs/screenshots/panel-nvidia.jpg)

**Komputer z grafiką zintegrowaną**

![Panel CPU + iGPU z aktywnymi ścieżkami do pamięci RAM i SSD](docs/screenshots/panel-igpu.jpg)

## Instalacja na Windows 11

Na monitorowanym komputerze otwórz PowerShell i wykonaj poniższe polecenia. Potrzebny jest [Git dla Windows](https://git-scm.com/download/win).

```powershell
cd $HOME
git clone https://github.com/kitamo1981/RemoteHwinfo.git
cd RemoteHwinfo
.\Instaluj.cmd
.\Uruchom.cmd
```

Instalator przygotuje środowisko Pythona i wymagane biblioteki. Po udanym uruchomieniu Stan PC działa w zasobniku obok zegara. Jeśli pojawi się lista adresów, wybierz kartę sieciową. Aby skonfigurować autostart po zalogowaniu do Windows, otwórz okno z menu ikony i zaznacz **Uruchom ze startem systemu**.

## Instalacja na Ubuntu i Debianie

Na monitorowanym komputerze, także przez SSH, wykonaj:

```bash
git clone https://github.com/kitamo1981/RemoteHwinfo.git
cd RemoteHwinfo
bash uruchom.sh --bind <local ip adress>
```

Zastąp `192.168.1.35` lokalnym adresem tego komputera. Skrypt sprawdzi zależności i w razie potrzeby je doinstaluje. Jeśli brakuje Gita, zainstaluj go poleceniem `sudo apt install git`.

Aby monitor startował po włączeniu Ubuntu i działał po wylogowaniu z SSH, zatrzymaj poprzednią instancję i uruchom w tym samym katalogu:

```bash
bash instaluj-usluge.sh
```

## Podgląd i aktualizacje

Na drugim urządzeniu otwórz adres podany przez monitor, np. `http://<local adress>:8780/`. Dostęp możesz zawęzić do wybranych adresów przez `viewer_ips` w pliku `konfiguracja.json`.

Na Windowsie Stan PC uruchomiony z klonu Git sprawdza aktualizacje przy starcie i oferuje pobranie zmian z restartem. Na Linuksie wykonaj `git pull --ff-only` w katalogu `RemoteHwinfo` i uruchom monitor ponownie. Szczegóły konfiguracji, temperatur i usługi systemd znajdziesz w [pełnej instrukcji](START.md).
