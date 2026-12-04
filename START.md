# Stan PC

Panel do podglądu wydajności komputera przez przeglądarkę w sieci lokalnej. Uruchom program tylko na komputerze, który chcesz monitorować.

## Uruchomienie na Windows 11

1. Rozpakuj cały ZIP w zapisywalnym katalogu na monitorowanym komputerze. Otwórz **Instaluj.cmd**, aby sprawdzić pliki i przygotować zależności. Jeśli brakuje zgodnego Pythona, skrypt instaluje Python 3.12 dla bieżącego użytkownika przez WinGet. WinGet może wyświetlić własną prośbę o potwierdzenie.
2. Uruchom **Uruchom.cmd**. Ten skrypt też sprawdza pliki i przygotowuje zależności, jeśli trzeba. Po udanym starcie monitor pojawia się w zasobniku. Jeśli otworzy się lista adresów, wybierz adres karty, za pomocą której komputer łączy się z domowym routerem i kliknij **Uruchom**.
3. Z menu ikony wybierz **Pokaż okno**, żeby odczytać adres panelu. Otwórz go na drugim komputerze. Dla hosta pod adresem `192.168.1.108` byłby to `http://192.168.1.108:8780/`.
4. Zminimalizuj okno przyciskiem **–**, aby schować je do zasobnika obok zegara. Monitor nadal zbiera dane. Z menu ikony możesz przywrócić okno, otworzyć panel WWW lub zakończyć monitor. Ikona może być pod strzałką ukrytych ikon. Zamknięcie okna przyciskiem **×** kończy monitor.
5. Zaznacz **Uruchom ze startem systemu**, aby Stan PC automatycznie pojawiał się w zasobniku po zalogowaniu do Windows. Odznacz opcję, aby go usunąć z autostartu dla swojego konta. Jeśli przenosisz katalog Stan PC, włącz opcję ponownie z nowej lokalizacji.

Przy uruchomieniu Stan PC sprawdza aktualizacje w tle, jeśli działa z repozytorium Git na gałęzi `main`. Gdy na `origin/main` jest nowsza wersja, wybierz **Zaktualizuj i uruchom ponownie** lub **Później**. Jeśli masz lokalne zmiany śledzonych plików, przed aktualizacją zapisz je lub odłóż. Instalację pobraną jako ZIP zaktualizuj ręcznie.

## Uruchomienie na Linuksie

Rozpakuj ZIP na monitorowanym komputerze i wejdź do katalogu **Stan-PC**. Na Ubuntu i Debianie instalator może doinstalować Python i obsługę środowiska wirtualnego przez APT, używając `sudo` w razie potrzeby. Na innych dystrybucjach wymagany jest Python 3.10 lub nowszy z modułami `venv` i `ensurepip`.

```bash
bash instaluj.sh
```

Po instalacji uruchom monitor. Możesz także od razu użyć `uruchom.sh`, który wykona kontrolę i instalację brakujących zależności przed startem.

```bash
bash uruchom.sh --bind 192.168.1.35
```

Wpisz adres monitorowanego komputera w miejsce `192.168.1.35`. Otwórz na drugim komputerze adres pokazany w terminalu. Po zapisaniu `host_ip` w **konfiguracja.json** możesz pominąć `--bind`. Proces działa bez pulpitu graficznego. W terminalu zatrzymasz go przez **Ctrl+C**.

### Autostart i praca w tle przez systemd

Zatrzymaj wcześniej uruchomiony monitor. W katalogu repozytorium lub rozpakowanej aplikacji uruchom polecenie jako zwykły użytkownik z uprawnieniami `sudo`. Podaj lokalny adres monitorowanego komputera.

```bash
bash instaluj-usluge.sh 192.168.1.35
```

Skrypt przygotuje środowisko Pythona i zarejestruje usługę `stan-pc.service`. Monitor ruszy od razu, wystartuje po ponownym uruchomieniu Ubuntu i będzie działał po wylogowaniu z SSH. Systemd uruchomi go ponownie po awarii. Usługa działa z uprawnieniami użytkownika, który ją zainstalował.

```bash
systemctl status stan-pc --no-pager
sudo journalctl -u stan-pc -n 50 --no-pager
```

Po pobraniu aktualizacji wykonaj `bash instaluj.sh`, a następnie `sudo systemctl restart stan-pc`. Aby wyłączyć autostart i zatrzymać usługę, wykonaj `sudo systemctl disable --now stan-pc`.

### Praca w tle bez systemd

Aby monitor działał dalej po wylogowaniu z SSH, uruchom poniższe polecenia w katalogu **Stan-PC**.

```bash
umask 077
nohup bash uruchom.sh --bind 192.168.1.35 </dev/null >stan-pc.log 2>&1 &
echo $! >stan-pc.pid
```

Adres panelu odczytasz poleceniem `cat stan-pc.log`. Aby zatrzymać działającą instancję, użyj `kill "$(cat stan-pc.pid)"`.

Na Linuksie odczyty NVIDIA wymagają działającego `nvidia-smi`. CPU, RAM, procesy, dyski i sieć są odczytywane lokalnie przez monitor. Temperatura CPU i iGPU na Linuksie pochodzi z czujników udostępnionych przez sterowniki w `/sys`. Rankingi procesów GPU korzystają z liczników Windows.

## Co sprawdza instalator

Instalator sprawdza, czy pliki programu, panelu i grafik z listy `wymagane-pliki.txt` istnieją i mają treść. Komunikat wypisuje brakujące pliki. Odzyskasz je, ponownie rozpakowując pełny ZIP. Instalator używa istniejącego zgodnego Pythona i instaluje potrzebne biblioteki Pythona w środowisku aplikacji (`.venv` na Windowsie, `.venv-linux` na Linuksie). Pobranie zależności wymaga dostępu do repozytorium pakietów.

Dodatkowe odczyty NVIDIA przez `nvidia-smi` i temperatury przez Libre Hardware Monitor zależą od sprzętu i konfiguracji. Instalator przygotowuje podstawowy monitor i pozostawia sterowniki, zaporę oraz `konfiguracja.json` bez zmian.

## Adres IP i dostęp

W przeglądarce pole **Adres IP komputera** pozwala przejść do innego komputera ze Stan PC. Wpisz sam adres IPv4 i kliknij **Otwórz**. Po otwarciu adresu panel automatycznie pobiera dane. Każdy monitorowany komputer musi mieć uruchomiony monitor.

Aby zapisać ustawienia na monitorowanym komputerze, skopiuj plik **konfiguracja.przyklad.json** jako **konfiguracja.json** w folderze programu. Przykład dla hosta `192.168.1.108` i jednego odbiorcy:

```json
{
  "host_ip": "192.168.1.108",
  "viewer_ips": ["192.168.1.71"]
}
```

- **host_ip** wskazuje adres karty na monitorowanym komputerze. Ustaw `null`, aby aplikacja nadal sama wybrała kartę lub wyświetliła wybór.
- **viewer_ips** zawiera adresy komputerów, którym pozwalasz otworzyć panel w tej samej podsieci. Pusta lista `[]` pozwala otworzyć panel każdemu urządzeniu w tej podsieci. Na komputerze monitorowanym panel możesz otworzyć również przy ustawionej liście odbiorców.
- Zrestartuj aplikację po zmianie pliku. Zaktualizuj wpisy, jeśli router przydzieli urządzeniom inne adresy.

Starsze pole `access_code` jest ignorowane, więc dotychczasowe pliki konfiguracji działają po aktualizacji.

## Terminal SSH pod sekcją Sieć

Standardowy instalator na monitorowanym komputerze przygotowuje OpenSSH i certyfikat HTTPS. Na Windowsie uruchom `Instaluj.cmd` i zatwierdź komunikat administratora. Na Ubuntu lub Debianie uruchom `bash instaluj.sh --bind ADRES_IP` albo `bash instaluj-usluge.sh ADRES_IP` dla usługi systemd. Instalator zachowuje istniejące certyfikaty i jawne ustawienia `ssh_terminal`. Standardowy port lokalnego SSH to 22.

Jeśli instalator wygenerował certyfikat lokalny, skopiuj publiczny `tls/root-ca.cer` bezpiecznym kanałem na urządzenia, z których otwierasz panel, i dodaj go do ich magazynu zaufanych głównych urzędów. Na Windowsie zrób to w PowerShellu bieżącego użytkownika po skopiowaniu pliku:

```powershell
certutil -user -addstore Root .\root-ca.cer
```

Instalator Windows dodaje własny certyfikat zaufania dla konta, które go uruchomiło. Dla istniejącego certyfikatu z `mkcert` użyj publicznego certyfikatu CA z maszyny, na której utworzono certyfikat. Klucz prywatny zostaje na monitorowanym komputerze.

Otwórz adres HTTPS, rozwiń **Sieć → Terminal SSH** i kliknij **Połącz**. Dopiero wtedy pojawi się formularz logowania do konta SSH.

### Instalator z Windowsa dla Ubuntu lub Debiana

Na komputerze z Windows 11, z którego otwierasz panel, uruchom w katalogu aktualnego RemoteHwinfo:

```powershell
.\Konfiguruj-Terminal-SSH.cmd -Address 192.168.1.35
```

Wpisz login konta SSH na Ubuntu z uprawnieniami sudo. Ubuntu musi mieć uruchomiony OpenSSH i dostęp do GitHuba. Jeśli klient SSH pyta o zaufanie do hosta przy pierwszym połączeniu, porównaj odcisk klucza z odciskiem wyświetlonym na Ubuntu. Skrypt w razie potrzeby instaluje mkcert przez WinGet lub pobiera zweryfikowaną wersję przenośną, przygotowuje certyfikat, przesyła pliki przez SSH, instaluje lub aktualizuje usługę `stan-pc` i otwiera panel HTTPS. SSH i sudo mogą poprosić o hasło.

Jeśli konfiguracja na Ubuntu zakończyła się, a ostatni test HTTPS się nie powiódł, użyj `-VerifyOnly`, aby ponownie sprawdzić i otworzyć istniejący panel.

Instalator domyślnie używa katalogu `~/RemoteHwinfo` na Ubuntu. Dla innego katalogu użyj np. `-RemoteDirectory /opt/RemoteHwinfo`, jeśli konto ma do niego dostęp zapisu. Gdy świadomie wymieniasz istniejący certyfikat, dodaj `-ReplaceCertificate`. Dostęp z innych przeglądarek po wymianie wymaga zaufania do wystawcy nowego certyfikatu.

### Konfiguracja ręczna

1. Uruchom OpenSSH Server na monitorowanym komputerze. Sprawdź logowanie lokalne poleceniem `ssh -o PreferredAuthentications=password LOGIN@127.0.0.1`. Terminal używa powłoki logowania konta na Linuksie. Na Windowsie ustaw PowerShell jako domyślną powłokę według [instrukcji Microsoft](https://learn.microsoft.com/pl-pl/windows-server/administration/openssh/openssh-server-configuration#konfigurowanie-domyślnej-powłoki-dla-protokołu-ssh-w-systemie-windows).
2. Zapisz certyfikat PEM jako `tls/panel.pem`, a odpowiadający mu klucz prywatny jako `tls/panel-key.pem`, względem katalogu konfiguracji monitora. Certyfikat musi obejmować adres IP wpisywany w przeglądarce. Przeglądarka musi ufać jego wystawcy. Klucz TLS powinien być dostępny wyłącznie dla użytkownika monitora i zapisany w formacie PEM bez hasła.

   Przykład z [mkcert](https://github.com/FiloSottile/mkcert) dla Ubuntu pod adresem `192.168.1.35`. Polecenia wykonaj na urządzeniu, z którego otwierasz panel, po zainstalowaniu mkcert. Zastąp adres adresem monitorowanego komputera.

   ```text
   mkcert -install
   mkcert -cert-file panel.pem -key-file panel-key.pem 192.168.1.35
   ```

   Oba wygenerowane pliki przenieś bezpiecznie do katalogu `tls` na monitorowanym komputerze. Na Linuksie ustaw `chmod 600 tls/panel-key.pem` jako użytkownik uruchamiający monitor. Klucz CA `rootCA-key.pem` pozostaje na urządzeniu, które utworzyło certyfikat. Na dodatkowych urządzeniach odbiorczych zainstaluj tylko publiczny certyfikat CA.
3. Zrestartuj monitor i otwórz podany adres HTTPS, na przykład `https://192.168.1.35:8780/`. Formularz logowania otwiera **Sieć → Terminal SSH → Połącz**. Na hosty mieszające HTTP i HTTPS wchodź bezpośrednio przez adres podany przez monitor.

Monitor sprawdza publiczne klucze OpenSSH w `/etc/ssh` na Linuksie i `%ProgramData%/ssh` na Windowsie. Jeśli katalog konfiguracji zawiera plik `known_hosts`, monitor używa zapisanych tam kluczy. Dla portu 22 wiersz ma format `127.0.0.1 ssh-ed25519 KLUCZ_PUBLICZNY`. Dla własnego portu, np. 2222, wpisz `[127.0.0.1]:2222 ssh-ed25519 KLUCZ_PUBLICZNY`. Klucz odczytaj z pliku publicznego tego serwera.

Pole `ssh_terminal` możesz pominąć lub ustawić na `null`, aby użyć automatycznej konfiguracji. W trybie automatycznym podgląd pozostaje dostępny przez HTTP, gdy certyfikat, klucz lub biblioteka terminala nie są gotowe. Ustaw `"ssh_terminal": false`, żeby wyłączyć terminal. Własne ścieżki i port można podać jawnie:

```json
{
  "host_ip": "192.168.1.35",
  "ssh_terminal": {
    "certificate": "tls/panel.pem",
    "private_key": "tls/panel-key.pem",
    "known_hosts": "known_hosts",
    "port": 2222
  }
}
```

Odświeżenie strony w tej samej przeglądarce przywraca aktywną sesję i ostatnie wyjście terminala. **Rozłącz**, polecenie `exit`, restart monitora lub około pięciu minut bez kontaktu z przeglądarką kończą sesję. Logowanie używa konta SSH, np. hasła konta Windows, a nie kodu PIN Windows Hello. Konfiguracja pozostawia polecenia w granicach uprawnień tego konta. Hasło jest przekazywane lokalnemu serwerowi SSH przy logowaniu. Do wznowienia używana jest sesja przeglądarki.

## Gdy drugi komputer nie może się połączyć

Sprawdź, czy oba urządzenia są w tej samej podsieci i czy adres jest aktualny. Najpierw otwórz adres panelu w przeglądarce na monitorowanym komputerze. Jeśli działa tylko tam, sprawdź Zaporę Windows oraz profil sieci. Na sieci gościnnej router może blokować komunikację między urządzeniami.

W zaufanej sieci domowej z profilem **Prywatna** możesz dodać regułę przychodzącą dla TCP 8780. Poniższe polecenie uruchom jako administrator w PowerShellu. Zastąp `192.168.1.108` adresem wyświetlonym przez panel.

```powershell
New-NetFirewallRule -DisplayName 'Stan PC LAN' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8780 -LocalAddress 192.168.1.108 -RemoteAddress LocalSubnet -Profile Private
```

Przy ustawionej liście odbiorców możesz też zawęzić regułę zapory do ich adresów. Wstaw ich IPv4 w miejsce `LocalSubnet`. Regułę usuniesz poleceniem `Remove-NetFirewallRule -DisplayName 'Stan PC LAN'`.

Panel używa HTTPS, gdy terminal SSH jest gotowy. Podgląd bez terminala jest dostępny przez HTTP. Nie przekierowuj portu na routerze.

## Jak odczytywać dane

- CPU, RAM, lista procesów oraz transfery odświeżają się co 2 sekundy. Wykresy CPU, RAM, pobierania i wysyłania pokazują ostatnie 2 minuty od otwarcia panelu.
- Segmenty odwzorowują łączne użycie VRAM i RAM. Animacja GPU przyspiesza według aktywności GPU, animacja CPU według użycia procesora, a ruch w RAM według jego zajętości. Panel respektuje preferencję ograniczenia ruchu ustawioną w systemie.
- **Rdzenie i temperatury**. Wybierz blok na matrycy CPU, aby zobaczyć jego obciążenie i odczyty poszczególnych wątków. Gdy system nie udostępnia przypisania wątków do rdzeni, matryca pokazuje wątki logiczne. Widok CPU + iGPU pokazuje temperatury CPU i iGPU osobno.
  - **Windows**. Uruchom [Libre Hardware Monitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) na monitorowanym komputerze i pozostaw go włączonego. Stan PC odczytuje z WMI temperaturę pakietu CPU, a przy jej braku korzysta z dostępnych czujników rdzeni. Dla iGPU używa czujnika GPU Core lub GPU Package przypisanego do wykrytego adaptera. Dla kart NVIDIA pierwszeństwo ma `nvidia-smi`.
  - **Linux**. Temperaturę CPU Stan PC odczytuje między innymi z `coretemp` (Intel) i `k10temp` (AMD). Temperatura Radeona 780M pochodzi z czujnika amdgpu. Intel UHD 610 otrzymuje temperaturę, jeśli sterownik udostępnia czujnik samego iGPU. NVIDIA korzysta z `nvidia-smi`.
  - **Kreska** oznacza brak dostępnego, jednoznacznego odczytu. Temperatura całego CPU nie zastępuje odczytu iGPU.
- Rankingi CPU, RAM, GPU i VRAM pokazują po trzy osobne procesy. CPU procesu podano w procentach łącznego czasu dostępnego na wszystkich wątkach logicznych. RAM oznacza RSS, czyli pamięć rezydentną, która może obejmować strony współdzielone między procesami.
- **GPU NVIDIA** korzysta z `nvidia-smi` oraz, gdy karta została jednoznacznie dopasowana, z liczników WDDM danego adaptera. WDDM uzupełnia użycie silników GPU (np. kodera wideo) i zajętość pamięci dedykowanej. Animacja uwydatnia niskie dodatnie obciążenie, a procent pokazuje odczyt. Rankingi GPU i VRAM korzystają z liczników Windows (WDDM), odpytywanych w tle co kilka sekund. Ranking GPU bierze największe użycie pojedynczego silnika danego procesu na wszystkich kartach. Ranking VRAM sumuje pamięć dedykowaną procesu z dostępnych kart. Jeżeli system nie udostępnia liczników, ranking to sygnalizuje.
- **Grafika zintegrowana**. Gdy nie wykryto karty NVIDIA, panel **CPU + iGPU** pokazuje m.in. Intel UHD Graphics 610 z Pentium Gold G6405 i Radeon 780M z Ryzen 7 8745H/HS. W Windows monitor rozpoznaje także adaptery Intel UHD, HD i Iris Xe identyfikowane przez sterownik. Odczyty obciążenia i pamięci współdzielonej wymagają dopasowania liczników WDDM do adaptera. Na Linuksie Radeon 780M korzysta z odczytów amdgpu i pokazuje wartość GTT, gdy jest dostępna. Brak odczytu jest oznaczony kreską. Gdy monitor nie rozpozna żadnej grafiki, widoczne są panele CPU, RAM i dysków.
- Po wykryciu karty NVIDIA główny rząd przełącza się na układ CPU, niezależna karta GPU, RAM i NVMe. Dwie pary ścieżek PCIe wiodą od ramki procesora do złącza karty. Turkus oznacza ruch do GPU, fiolet ruch od GPU. Kierunki reagują na osobne odczyty NVML, gdy sterownik je udostępnia. Przy braku odczytu animacja tego kierunku odzwierciedla aktywność GPU.
- W układzie z osobną kartą GPU ścieżki CPU → RAM i CPU ↔ M.2 biegną górą nad grafiką karty. Ruch na połączeniu RAM jest animowany według obciążenia CPU. Ruch do M.2 oznacza zapis, a ruch w stronę CPU odczyt. Ścieżki PCIe do karty nadal biegną osobno.
- W widoku APU impulsy biegną od krawędzi ramki po trzech miedzianych wiązkach (4, 3 i 2 ścieżki) do złączy RAM. Osobna para ścieżek prowadzi do złącza M.2. Ich tempo odzwierciedla obciążenie iGPU. Łącze SSD uaktywnia się według zmierzonego odczytu lub zapisu, osobno dla obu kierunków. Impulsy ilustrują odczyty licznika, a nie przebieg elektryczny magistrali.
- Na grafice modułu NVMe jedna kostka odpowiada jednemu wykrytemu dyskowi fizycznemu, również gdy jest to HDD lub SSD SATA. Przy odczycie turkusowe impulsy biegną od kości do złącza M.2. Przy zapisie bursztynowe impulsy biegną od złącza do kości. Oba kierunki mogą być widoczne jednocześnie. Pionowy moduł ma tę samą wysokość co pozostałe ilustracje. Przy większej liczbie dysków kości układają się w dwóch kolumnach. Pełny model dysku jest widoczny po wskazaniu kości lub w tabeli.
- Na Linuksie grafika i tabela używają całych dysków wykrytych w `/sys/block`. Partycje i wirtualne urządzenia, takie jak `loop` i `dm-*`, nie dostają osobnych kostek ani liczników fizycznych. Pojemności zamontowanych woluminów pozostają dostępne niżej.
- Pod grafiką dysku **Top 3 · zapis procesów** pokazuje bieżącą prędkość zapisu trzech procesów według liczników I/O. W Windows licznik procesu obejmuje również inne rodzaje zapisu I/O (np. sieciowy) i nie wskazuje konkretnego dysku. Tabela dysków pokazuje osobno liczniki ich fizycznych urządzeń.
- **Teraz** pokazuje bieżący odczyt i zapis każdego dysku w bajtach na sekundę. **Sesja** pokazuje sumy od startu Stan PC, z pominięciem danych zapisanych wcześniej. Przy autostarcie pomiar zaczyna się, gdy system uruchomi monitor. Restart monitora zaczyna nową sesję.
- **Zapis godzinowy** pokazuje, ile bajtów program szacuje na godzinę według średniej z całego czasu pomiaru, łącznie z okresami bez zapisu. Gwiazdka oznacza szacunek na podstawie pomiaru krótszego niż godzina. Przycisk **Wyzeruj pomiar godzinowy** rozpoczyna nowy pomiar tej średniej dla wszystkich dysków. Pojemność woluminów jest w rozwijanej sekcji.
- Rozwiń **Procesy z największym odczytem i zapisem**, a następnie wybierz dysk. Każdy dysk ma osobne Top 5 odczytu i zapisu dla sesji oraz ostatnich 60 minut. Ranking godzinny pokazuje zarejestrowane bajty, a kolumna **Zapis godzinowy** szacowane tempo. Rankingi zachowują dane zebrane dla zakończonych procesów. Zapis buforowany może pojawić się pod nazwą procesu systemowego.
- Gdy transfery wszystkie pokazują kreskę mimo obciążenia, uruchom `diskperf -y` w wierszu polecenia jako administrator i ponownie uruchom Windows, jeśli wymaga tego komunikat.
- **Sieć** pokazuje pobieranie i wysyłanie w Mb/s dla karty używanej przez panel. Transfery dysków są podawane w bajtach na sekundę.

Ręczny start ze wskazaniem adresu (PowerShell, po pierwszym uruchomieniu):

```powershell
.\.venv\Scripts\python.exe monitor.py --bind 192.168.1.108
```

Do podglądu wyłącznie na monitorowanym komputerze użyj `--bind 127.0.0.1`.

## Włączanie rankingu dla poszczególnych dysków

Panel zawsze udostępnia osobną sekcję **Łącznie według liczników procesów**. Pomiar według dysku wymaga dostępu do zdarzeń dyskowych na monitorowanym komputerze.

**Windows.** Zainstaluj .NET 8 SDK na komputerze, na którym zbudujesz moduł. W katalogu repozytorium wykonaj w PowerShellu poniższe polecenie. Przykład tworzy samodzielny moduł Windows x64, który możesz też skopiować wraz z całym folderem `disk-trace\out` do aplikacji na innym komputerze. Po zbudowaniu zatrzymaj poprzednią instancję Stan PC i uruchom `Uruchom.cmd` jako administrator, aby moduł mógł rozpocząć śledzenie ETW.

```powershell
dotnet publish .\disk-trace\DiskTrace.csproj -c Release -r win-x64 --self-contained true -o .\disk-trace\out
```

**Ubuntu.** Zainstaluj `bpftrace` (sprawdzony format wyjścia pakietu od wersji 0.20). Jądro musi udostępniać BTF i zdarzenie `block:block_bio_queue`. Śledzenie zwykle wymaga podwyższonych uprawnień. Po zwykłej instalacji Stan PC możesz zatrzymać poprzednią instancję i uruchomić poniższy przykład w katalogu aplikacji. Podstaw adres monitorowanego komputera. Domyślna usługa uruchamiana jako zwykły użytkownik zachowuje ranking łączny, jeśli system odmawia dostępu do pomiaru według dysku.

```bash
sudo apt install bpftrace
sudo .venv-linux/bin/python -X utf8 monitor.py --bind 192.168.1.35
```

## Dokumentacja

- [psutil 7.2.2](https://psutil.readthedocs.io/stable/)
- [Zapora Windows — New-NetFirewallRule](https://learn.microsoft.com/powershell/module/netsecurity/new-netfirewallrule)
- [Microsoft — GPU w Menedżerze zadań](https://devblogs.microsoft.com/directx/gpus-in-the-task-manager/)
- [NVIDIA — pomiary z nvidia-smi](https://nvidia.custhelp.com/app/answers/detail/a_id/4137)
