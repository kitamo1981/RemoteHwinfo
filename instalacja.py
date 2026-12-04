"""Prepare the local Stan PC Python environment."""
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
REQUIREMENTS = ROOT / "requirements.txt"


def prepare():
    windows = sys.platform == "win32"
    venv = ROOT / (".venv" if windows else ".venv-linux")
    python = venv / ("Scripts/python.exe" if windows else "bin/python")

    def works(*args):
        return python.is_file() and subprocess.run(
            [python, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).returncode == 0

    if not works("-c", "import sys; sys.exit(sys.version_info < (3, 10))"):
        print("Tworzę środowisko Pythona dla Stan PC.", flush=True)
        subprocess.run([sys.executable, "-m", "venv", venv], check=True)

    versions = dict(line.split("==") for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines())
    probe = (
        "import paramiko, psutil, sys; "
        f"sys.exit(psutil.__version__ != {versions['psutil']!r} "
        f"or paramiko.__version__ != {versions['paramiko']!r})"
    )

    def install(requirements, *options):
        if not works("-m", "pip", "--version"):
            subprocess.run([python, "-m", "ensurepip", "--upgrade"], check=True)
        subprocess.run([python, "-m", "pip", "install", *options, "-r", requirements], check=True)

    if not works("-c", probe):
        print("Instaluję biblioteki monitora i terminala SSH.", flush=True)
        install(REQUIREMENTS, "--force-reinstall")
        if not works("-c", probe):
            raise RuntimeError("Nie można załadować bibliotek monitora i terminala SSH.")
    if windows:
        if not python.with_name("pythonw.exe").is_file() or not works("-c", "import tkinter"):
            raise RuntimeError("Zainstaluj pełną wersję Pythona dla Windows z obsługą Tcl/Tk.")
        tray_probe = "import pystray, PIL.Image, PIL.ImageDraw"
        if not works("-c", tray_probe):
            print("Instaluję obsługę zasobnika Windows.", flush=True)
            install(ROOT / "requirements-windows.txt", "--force-reinstall")
            if not works("-c", tray_probe):
                raise RuntimeError("Nie można załadować obsługi zasobnika Windows.")
    print("Stan PC jest gotowy.")


if __name__ == "__main__":
    try:
        prepare()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Instalacja Stan PC nie powiodła się. Szczegóły: {error}")
