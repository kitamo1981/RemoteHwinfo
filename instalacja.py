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

    _, version = REQUIREMENTS.read_text(encoding="utf-8").strip().split("==", 1)
    probe = f"import psutil, sys; sys.exit(psutil.__version__ != {version!r})"
    if not works("-c", probe):
        print(f"Instaluję psutil {version}.", flush=True)
        if not works("-m", "pip", "--version"):
            subprocess.run([python, "-m", "ensurepip", "--upgrade"], check=True)
        subprocess.run([python, "-m", "pip", "install", "--force-reinstall", "-r", REQUIREMENTS], check=True)
        if not works("-c", probe):
            raise RuntimeError("psutil jest zainstalowany, ale nie można go załadować.")
    print("Stan PC jest gotowy.")


if __name__ == "__main__":
    try:
        prepare()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Instalacja Stan PC nie powiodła się. Szczegóły: {error}")
