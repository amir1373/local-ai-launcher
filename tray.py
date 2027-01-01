"""The icon beside the clock, drawn with Windows' own API so the app needs no extra package."""
import ctypes
import threading
import time
from ctypes import wintypes as w

WINDOW_CLASS = "LocalAITray"
WM_COMMAND_SHOW, WM_TRAY, WM_CLOSE, WM_DESTROY = 0x8001, 0x8002, 0x0010, 0x0002
LEFT_UP, RIGHT_UP = 0x0202, 0x0205
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("proc", WNDPROC), ("extra", ctypes.c_int), ("wnd_extra", ctypes.c_int),
                ("instance", w.HINSTANCE), ("icon", w.HICON), ("cursor", w.HANDLE), ("brush", w.HBRUSH),
                ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]


class ICONDATA(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("hwnd", w.HWND), ("id", w.UINT), ("flags", w.UINT), ("message", w.UINT),
                ("icon", w.HICON), ("tip", w.WCHAR * 128), ("state", w.DWORD), ("mask", w.DWORD), ("info", w.WCHAR * 256),
                ("version", w.UINT), ("title", w.WCHAR * 64), ("info_flags", w.DWORD), ("guid", ctypes.c_byte * 16),
                ("balloon", w.HICON)]


def _declare(dll, name, result, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = result, args


_declare(kernel32, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)
_declare(kernel32, "CreateMutexW", w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)
_declare(kernel32, "CloseHandle", w.BOOL, w.HANDLE)
_declare(user32, "RegisterClassW", w.ATOM, ctypes.POINTER(WNDCLASS))
_declare(user32, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
         ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
_declare(user32, "DefWindowProcW", LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_declare(user32, "DestroyWindow", w.BOOL, w.HWND)
_declare(user32, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_declare(user32, "FindWindowW", w.HWND, w.LPCWSTR, w.LPCWSTR)
_declare(user32, "GetMessageW", ctypes.c_int, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
_declare(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(w.MSG))
_declare(user32, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)
_declare(user32, "LoadImageW", w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
_declare(user32, "CreatePopupMenu", w.HMENU)
_declare(user32, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR)
_declare(user32, "DestroyMenu", w.BOOL, w.HMENU)
_declare(user32, "TrackPopupMenu", w.BOOL, w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID)
_declare(user32, "SetForegroundWindow", w.BOOL, w.HWND)
_declare(user32, "GetCursorPos", w.BOOL, ctypes.POINTER(w.POINT))
_declare(shell32, "Shell_NotifyIconW", w.BOOL, w.DWORD, ctypes.POINTER(ICONDATA))


def only_copy(wait):
    """True when no other copy of the app is open. Waits for one that is just closing."""
    until = time.time() + wait
    while True:
        mutex = kernel32.CreateMutexW(None, False, "LocalAI-single-window")
        if ctypes.get_last_error() != 183:
            shell32.SetCurrentProcessExplicitAppUserModelID("LocalAI.Launcher")
            return True
        kernel32.CloseHandle(mutex)
        if time.time() > until:
            return False
        time.sleep(0.3)


def show_running_app():
    """Asks the copy of the app that is already open to show its window. False when there is none."""
    hwnd = user32.FindWindowW(WINDOW_CLASS, None)
    return bool(hwnd and user32.PostMessageW(hwnd, WM_COMMAND_SHOW, 0, 0))


class Tray:
    """on_open runs for a left click; menu() returns [(text, action, enabled)], with None for a line between items.

    Both run on this icon's own thread, so they must only hand work to the window."""

    def __init__(self, icon, tip, on_open, menu):
        self.icon, self.tip, self.on_open, self.menu = str(icon), tip, on_open, menu
        self.hwnd, self.shown, self.ready = None, False, threading.Event()
        threading.Thread(target=self.run, daemon=True).start()
        self.ready.wait(5)

    def run(self):
        self.proc = WNDPROC(self.handle)  # kept, or Windows would call freed memory
        instance = kernel32.GetModuleHandleW(None)
        cls = WNDCLASS(proc=self.proc, instance=instance, name=WINDOW_CLASS)
        user32.RegisterClassW(ctypes.byref(cls))
        self.restarted = user32.RegisterWindowMessageW("TaskbarCreated")
        self.hwnd = user32.CreateWindowExW(0, WINDOW_CLASS, self.tip, 0, 0, 0, 0, 0, None, None, instance, None)
        self.data = ICONDATA(size=ctypes.sizeof(ICONDATA), hwnd=self.hwnd, id=1, flags=1 | 2 | 4, message=WM_TRAY,
                             icon=user32.LoadImageW(None, self.icon, 1, 0, 0, 0x10 | 0x40), tip=self.tip)
        for _ in range(8):  # right after sign-in, the taskbar can take a moment
            self.shown = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.data)))
            if self.shown:
                break
            time.sleep(0.5)
        self.ready.set()
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(ctypes.byref(msg))

    def handle(self, hwnd, msg, wparam, lparam):
        if msg == WM_COMMAND_SHOW or msg == WM_TRAY and lparam == LEFT_UP:
            self.on_open()
        elif msg == WM_TRAY and lparam == RIGHT_UP:
            self.pop_up(hwnd)
        elif msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
        elif msg == WM_DESTROY:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.data))
            user32.PostQuitMessage(0)
        elif msg and msg == getattr(self, "restarted", None):  # Explorer restarted and lost the icon
            self.shown = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.data)))
        else:
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        return 0

    def pop_up(self, hwnd):
        items, menu, at = self.menu(), user32.CreatePopupMenu(), w.POINT()
        for i, item in enumerate(items):
            if item:
                user32.AppendMenuW(menu, 0 if item[2] else 1, i + 1, item[0])
            else:
                user32.AppendMenuW(menu, 0x800, 0, None)
        user32.GetCursorPos(ctypes.byref(at))
        user32.SetForegroundWindow(hwnd)  # without this the menu stays open when you click elsewhere
        pick = user32.TrackPopupMenu(menu, 0x100 | 0x2, at.x, at.y, 0, hwnd, None)
        user32.DestroyMenu(menu)
        if pick:
            items[pick - 1][1]()

    def set_tip(self, tip):
        if self.shown and tip != self.data.tip:
            self.data.tip = tip[:127]
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.data))

    def remove(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
