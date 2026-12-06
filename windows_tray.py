"""Desktop controls for the Stan PC monitor on Windows."""
import ctypes
from functools import partial
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser
import winreg

from PIL import Image, ImageDraw
import pystray

import monitor
import windows_update


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Stan PC"
AUTOSTART_TASK = "Stan PC Autostart"


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _task_script():
    return monitor.ROOT / "zadanie-admin.ps1"


def _powershell_path():
    return str(
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )


def _autostart_task_exists():
    try:
        result = subprocess.run(
            ["schtasks.exe", "/Query", "/TN", AUTOSTART_TASK],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _delete_registry_autostart():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_NAME)
    except FileNotFoundError:
        pass


def autostart_enabled():
    if _autostart_task_exists():
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
    except FileNotFoundError:
        return False
    return True


def set_autostart(enabled, config, bind):
    script = _task_script()
    if not enabled:
        _delete_registry_autostart()
        if _autostart_task_exists() and script.is_file():
            subprocess.run(
                [_powershell_path(), "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(script), "-RemoveAutostart"],
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return

    custom_config = config if config.resolve() != monitor.CONFIG else None
    if is_admin() and script.is_file():
        args = [_powershell_path(), "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(script), "-SetAutostart"]
        if custom_config is not None:
            args += ["-ConfigPath", str(custom_config.resolve())]
        if bind is not None:
            args += ["-BindAddress", str(bind)]
        subprocess.run(
            args,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        _delete_registry_autostart()
        return

    command = windows_update.launch_command(custom_config, bind, hidden=True)
    value = subprocess.list2cmdline(command)
    if len(value.encode("utf-16-le")) // 2 > 260:
        raise ValueError("Ścieżka autostartu jest za długa. Przenieś Stan PC do krótszej ścieżki.")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, value)


def startup_networks(args):
    attempts = 10 if args.start_hidden else 1
    for attempt in range(attempts):
        try:
            address, viewers, networks, terminal = monitor.configured_networks(args)
            choices = {str(ip): ip for ip in networks if not ip.is_loopback}
            if address is None and not choices:
                raise ValueError("Nie znaleziono aktywnego adresu IPv4 w sieci lokalnej.")
            return address, viewers, networks, terminal, choices
        except (OSError, ValueError):
            if attempt == attempts - 1:
                raise
            time.sleep(2)


def main():
    parser = monitor.argument_parser()
    parser.add_argument("--start-hidden", action="store_true", help="Uruchom w zasobniku")
    args = parser.parse_args()
    root = tk.Tk()
    root.title("Stan PC")
    root.withdraw()
    try:
        address, viewers, networks, terminal, choices = startup_networks(args)
    except (OSError, ValueError) as error:
        messagebox.showerror("Stan PC", str(error), parent=root)
        root.destroy()
        return

    commands = queue.SimpleQueue()
    server = None
    url = None
    autostart_bind = args.bind
    updating = False
    restart = None

    def open_panel():
        if url:
            webbrowser.open(url)
        else:
            restore()

    def restore():
        root.deiconify()
        root.lift()

    def hide_minimized():
        if tray.visible and root.state() == "iconic":
            root.withdraw()

    def hide_after_start():
        if url and tray.visible:
            root.withdraw()

    def show_without_tray():
        if url and not tray.visible and root.state() == "withdrawn":
            restore()

    def close():
        if not updating:
            root.quit()

    def show_update(target):
        nonlocal updating, restart
        dialog = tk.Toplevel(root)
        dialog.title("Aktualizacja Stan PC")
        dialog.resizable(False, False)
        content = ttk.Frame(dialog, padding=18)
        content.pack(fill="both", expand=True)
        message = tk.StringVar(value="Nowa wersja Stan PC jest dostępna na GitHubie.")
        ttk.Label(content, textvariable=message, wraplength=310).pack(anchor="w", pady=(0, 12))

        def dismiss():
            if not updating:
                dialog.destroy()

        def finished(error=None):
            nonlocal updating, restart
            updating = False
            dialog.destroy()
            if error is not None:
                messagebox.showerror("Aktualizacja Stan PC", error, parent=root)
                return
            restart = windows_update.launch_command(args.config, autostart_bind, args.start_hidden)
            close()

        def perform_update():
            try:
                windows_update.install_update(monitor.ROOT, target)
            except (OSError, subprocess.SubprocessError, RuntimeError) as error:
                details = getattr(error, "stderr", None) or str(error)
                commands.put(partial(finished, "Nie udało się dokończyć aktualizacji.\n\n" + details.strip()[-900:]))
            else:
                commands.put(finished)

        def accept():
            nonlocal updating
            updating = True
            message.set("Aktualizuję Stan PC…")
            apply_button.configure(state="disabled")
            later_button.configure(state="disabled")
            threading.Thread(target=perform_update, daemon=True).start()

        apply_button = ttk.Button(content, text="Zaktualizuj i uruchom ponownie", command=accept)
        apply_button.pack(side="left")
        later_button = ttk.Button(content, text="Później", command=dismiss)
        later_button.pack(side="left", padx=(8, 0))
        dialog.protocol("WM_DELETE_WINDOW", dismiss)
        dialog.lift()

    def check_for_update():
        target = windows_update.available_update(monitor.ROOT)
        if target:
            commands.put(partial(show_update, target))

    icon_image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(icon_image)
    draw.rounded_rectangle((2, 2, 62, 62), radius=13, fill="#131b26")
    draw.line([(10, 36), (20, 36), (27, 21), (36, 44), (43, 31), (54, 31)],
              fill="#76e3ca", width=5, joint="curve")
    tray = pystray.Icon(
        "StanPC", icon=icon_image, title="Stan PC",
        menu=pystray.Menu(
            pystray.MenuItem("Pokaż okno", lambda: commands.put(restore), default=True),
            pystray.MenuItem("Otwórz panel WWW", lambda: commands.put(open_panel)),
            pystray.MenuItem("Zakończ", lambda: commands.put(close)),
        ),
    )
    def setup(icon):
        icon.visible = True
        commands.put(hide_after_start)

    def check_tray():
        while not commands.empty():
            callback = commands.get_nowait()
            callback()
        root.after(200, check_tray)

    frame = ttk.Frame(root, padding=18)
    frame.grid(sticky="nsew")
    ttk.Label(frame, text="Stan PC").grid(sticky="w")
    status = tk.StringVar(value="Wybierz adres IPv4 karty sieciowej.")
    ttk.Label(frame, textvariable=status).grid(sticky="w", pady=(5, 10))
    address_list = ttk.Combobox(frame, values=list(choices), state="readonly")
    address_list.grid(sticky="ew", pady=(0, 10))
    if choices:
        address_list.current(0)
    buttons = ttk.Frame(frame)
    buttons.grid(sticky="w")
    open_button = ttk.Button(buttons, text="Otwórz panel WWW", command=open_panel, state="disabled")
    open_button.pack(side="left")
    ttk.Button(buttons, text="Zakończ", command=close).pack(side="left", padx=(8, 0))

    autostart = tk.BooleanVar()

    def toggle_autostart():
        enabled = autostart.get()
        try:
            set_autostart(enabled, args.config, autostart_bind)
        except (OSError, ValueError) as error:
            autostart.set(not enabled)
            messagebox.showerror("Autostart Stan PC", str(error), parent=root)

    autostart_box = ttk.Checkbutton(frame, text="Uruchom ze startem systemu",
                                   variable=autostart, command=toggle_autostart, state="disabled")
    autostart_box.grid(sticky="w", pady=(12, 0))
    try:
        autostart.set(autostart_enabled())
    except OSError:
        pass

    def start(ip):
        nonlocal server, url, autostart_bind
        try:
            server = monitor.create_server(ip, viewers, networks, terminal, config_path=args.config)
        except (OSError, ValueError) as error:
            restore()
            messagebox.showerror("Stan PC", str(error), parent=root)
            return
        server.monitor.start()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .2}, daemon=True).start()
        url = f"{server.scheme}://{ip}:{monitor.PORT}/"
        status.set(url)
        address_list.grid_remove()
        start_button.pack_forget()
        open_button.configure(state="normal")
        if address is None and len(choices) > 1:
            autostart_bind = ip
        autostart_box.configure(state="normal")
        hide_after_start()
        if not tray.visible:
            root.after(1500, show_without_tray)
        threading.Thread(target=check_for_update, daemon=True).start()

    start_button = ttk.Button(buttons, text="Uruchom", command=lambda: start(choices[address_list.get()]))
    start_button.pack(side="left", padx=(8, 0))
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Unmap>", lambda event: root.after_idle(hide_minimized) if event.widget is root else None)
    automatic = address is not None or len(choices) == 1
    if automatic:
        root.after_idle(lambda: start(address if address is not None else next(iter(choices.values()))))
    else:
        root.deiconify()
    threading.Thread(target=tray.run, kwargs={"setup": setup}, daemon=True).start()
    root.after(200, check_tray)
    try:
        root.mainloop()
    finally:
        try:
            tray.stop()
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
            if restart:
                try:
                    subprocess.Popen(restart, cwd=monitor.ROOT)
                except OSError as error:
                    messagebox.showerror("Stan PC", f"Uruchom ponownie Uruchom.cmd.\n{error}", parent=root)
            root.destroy()


if __name__ == "__main__":
    main()
