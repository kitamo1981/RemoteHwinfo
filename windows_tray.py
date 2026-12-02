"""Desktop controls for the Stan PC monitor on Windows."""
import queue
from pathlib import Path
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser
import winreg

from PIL import Image, ImageDraw
import pystray

import monitor


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Stan PC"


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
    except FileNotFoundError:
        return False
    return True


def set_autostart(enabled, config, bind):
    if not enabled:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, RUN_NAME)
        except FileNotFoundError:
            pass
        return

    command = [str(Path(sys.executable).with_name("pythonw.exe")), "-X", "utf8",
               str(Path(__file__).resolve()), "--start-hidden"]
    if config.resolve() != monitor.CONFIG:
        command.extend(["--config", str(config.resolve())])
    if bind is not None:
        command.extend(["--bind", str(bind)])
    value = subprocess.list2cmdline(command)
    if len(value.encode("utf-16-le")) // 2 > 260:
        raise ValueError("Ścieżka autostartu jest za długa. Przenieś Stan PC do krótszej ścieżki.")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, value)


def startup_networks(args):
    attempts = 10 if args.start_hidden else 1
    for attempt in range(attempts):
        try:
            address, viewers, networks = monitor.configured_networks(args)
            choices = {str(ip): ip for ip in networks if not ip.is_loopback}
            if address is None and not choices:
                raise ValueError("Nie znaleziono aktywnego adresu IPv4 w sieci lokalnej.")
            return address, viewers, networks, choices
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
        address, viewers, networks, choices = startup_networks(args)
    except (OSError, ValueError) as error:
        messagebox.showerror("Stan PC", str(error), parent=root)
        root.destroy()
        return

    commands = queue.SimpleQueue()
    server = None
    url = None
    autostart_bind = args.bind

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

    def close():
        root.quit()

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
        commands.put(hide_minimized)

    def check_tray():
        while not commands.empty():
            callback = commands.get_nowait()
            callback()
            if callback is close:
                return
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
            server = monitor.create_server(ip, viewers, networks)
        except (OSError, ValueError) as error:
            restore()
            messagebox.showerror("Stan PC", str(error), parent=root)
            return
        server.monitor.start()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .2}, daemon=True).start()
        url = f"http://{ip}:{monitor.PORT}/"
        status.set(url)
        address_list.grid_remove()
        start_button.pack_forget()
        open_button.configure(state="normal")
        if address is None and len(choices) > 1:
            autostart_bind = ip
        autostart_box.configure(state="normal")

    start_button = ttk.Button(buttons, text="Uruchom", command=lambda: start(choices[address_list.get()]))
    start_button.pack(side="left", padx=(8, 0))
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Unmap>", lambda event: root.after_idle(hide_minimized) if event.widget is root else None)
    automatic = address is not None or len(choices) == 1
    if not args.start_hidden or not automatic:
        root.deiconify()
    if automatic:
        root.after_idle(lambda: start(address if address is not None else next(iter(choices.values()))))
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
                server.monitor.daily_disk_io.flush()
            root.destroy()


if __name__ == "__main__":
    main()
