"""The Linux stand-in for tray.py. Ubuntu has no tray that works without extra packages, so there is no icon: this only
keeps the app to one window and lets a second start bring that window to the front."""
import os
import socket
import threading
import time

ADDRESS = f"\0local-ai-launcher-{os.getuid()}"  # a name that the system frees when the app ends
_only = None


def only_copy(wait):
    """True when no other copy of the app is open. Waits for one that is just closing."""
    global _only
    until = time.time() + wait
    while True:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.bind(ADDRESS)
            s.listen()
            _only = s
            return True
        except OSError:
            s.close()
        if time.time() > until:
            return False
        time.sleep(0.3)


def show_running_app():
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(ADDRESS)
        return True
    except OSError:
        return False


class Tray:
    shown = False

    def __init__(self, icon, tip, on_open, menu):
        if _only:
            threading.Thread(target=self.listen, args=(on_open,), daemon=True).start()

    def listen(self, on_open):
        while True:
            try:
                _only.accept()[0].close()
            except OSError:
                return
            on_open()

    def set_tip(self, tip):
        pass

    def remove(self):
        pass
