"""Desktop controls for the Stan PC monitor on Windows."""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from PIL import Image, ImageDraw
import pystray

import monitor


def main():
    args = monitor.argument_parser().parse_args()
    root = tk.Tk()
    root.title("Stan PC")
    root.withdraw()
    try:
        address, viewers, networks = monitor.configured_networks(args)
    except (OSError, ValueError) as error:
        messagebox.showerror("Stan PC", str(error), parent=root)
        root.destroy()
        return

    choices = {str(ip): ip for ip in networks if not ip.is_loopback}
    if address is None and not choices:
        messagebox.showerror("Stan PC", "Nie znaleziono aktywnego adresu IPv4 w sieci lokalnej.", parent=root)
        root.destroy()
        return

    commands = queue.SimpleQueue()
    server = None
    url = None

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

    def start(ip):
        nonlocal server, url
        try:
            server = monitor.create_server(ip, viewers, networks)
        except (OSError, ValueError) as error:
            messagebox.showerror("Stan PC", str(error), parent=root)
            return
        server.monitor.start()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .2}, daemon=True).start()
        url = f"http://{ip}:{monitor.PORT}/"
        status.set(url)
        address_list.grid_remove()
        start_button.pack_forget()
        open_button.configure(state="normal")

    start_button = ttk.Button(buttons, text="Uruchom", command=lambda: start(choices[address_list.get()]))
    start_button.pack(side="left", padx=(8, 0))
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Unmap>", lambda event: root.after_idle(hide_minimized) if event.widget is root else None)
    root.deiconify()
    if address is not None or len(choices) == 1:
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
