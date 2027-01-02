"""Everything Local AI does that is not drawing: services, usage, models, coding and updates."""
import base64
import ctypes
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
from functools import cache
from pathlib import Path

import psutil

WIN = sys.platform == "win32"
ARM = platform.machine().lower() in ("arm64", "aarch64")
PLATFORM = "windows-x64" if WIN else "linux-arm64" if ARM else "linux-x64"
EXE = ".exe" if WIN else ""
NO_WINDOW = 0x08000000 if WIN else 0
DETACHED = {"creationflags": NO_WINDOW | 0x00000200} if WIN else {"start_new_session": True}
GB = 1024 ** 3
AGENT = {"User-Agent": "local-ai-launcher"}
BASALT_REPO = "jesdga95/basalt"
APP_REPO = "amir1373/local-ai-launcher"
# Families whose experts Basalt can keep in system RAM, so the file may be larger than the card.
SPLITS_TO_RAM = ("qwen4", "qwen3.8-flash", "qwen3.6-35b", "flash-next", "deepseek", "hy4", "ernie")


class Cancelled(Exception):
    pass


class Problem(Exception):
    """An error whose text is meant for the user."""


def home_dir():
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


class Settings:
    """settings.json beside the program. What the app installs lives in this folder, or beside it if Basalt already does."""

    def __init__(self, path=None):
        self.home = home_dir()
        self.path = Path(path) if path else self.home / "settings.json"
        drive = self.home.parent if (self.home.parent / "Basalt" / "app").exists() else self.home
        self.data = {
            "engine": "",
            "basalt_app": str(drive / "Basalt" / "app"),
            "llamacpp": str(drive / "LlamaCpp"),
            "uv": str(drive / "Basalt" / "uv" / f"uv{EXE}"),
            "openwebui": str(drive / "OpenWebUI"),
            "opencode": str(drive / "OpenCode"),
            "basalt_port": 8080,
            "strata_port": 8080,
            "ollama_port": 11434,
            "ollama_model": "",
            "openwebui_port": 3000,
            "opencode_port": 4096,
            "code_folders": [],
            "open_browser": True,
            "model_entries": {},
        }
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text("utf-8")))
            except ValueError as e:
                raise Problem(f"{self.path} is not valid JSON: {e}")

    def __getitem__(self, key):
        return self.data[key]

    def save(self):
        write_json(self.path, self.data)


def write_json(path, data):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", "utf-8")
    os.replace(tmp, path)


def child_env(extra=None):
    """The environment without what PyInstaller adds, so child programs load their own files."""
    env = dict(os.environ)
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        for key in ("TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH"):
            env.pop(key, None)
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if not p.startswith(bundle))
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        if WIN:
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        else:
            old = env.pop("LD_LIBRARY_PATH_ORIG", None)
            env.pop("LD_LIBRARY_PATH", None)
            if old:
                env["LD_LIBRARY_PATH"] = old
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env.update(extra or {})
    return env


def run(cmd, cwd=None, timeout=600, env=None):
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, env=child_env(env), stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, creationflags=NO_WINDOW)
    return p.returncode, p.stdout.decode("utf-8", "replace").strip()


def open_page(url):
    if WIN:
        webbrowser.open(url)
    else:
        subprocess.Popen(["xdg-open", url], env=child_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **DETACHED)


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_STATE = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"  # what Task Manager turned off


def read_user_registry(path, name):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def starts_with_windows(name="Local AI"):
    state = read_user_registry(RUN_STATE, name)
    return read_user_registry(RUN_KEY, name) is not None and not (state and state[0] % 2)


def start_with_windows(on, exe, name="Local AI"):
    """Lists the app among the programs that Windows opens at sign-in, or takes it out. It opens beside the clock."""
    import winreg
    try:
        for path in (RUN_KEY, RUN_STATE):
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
                if on and path == RUN_KEY:
                    winreg.SetValueEx(k, name, 0, winreg.REG_SZ, f'"{exe}" --tray')
                else:
                    try:
                        winreg.DeleteValue(k, name)
                    except FileNotFoundError:
                        pass
    except OSError as e:
        raise Problem(f"Windows did not accept the change: {e.strerror}.")


def add_menu_entry(exe, logo):
    """Linux: lists the app in the applications menu, since file managers there do not start programs."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    icon, entry = data / "icons" / "local-ai.png", data / "applications" / "local-ai.desktop"
    path = str(exe).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`").replace("%", "%%")
    try:
        for p in (icon, entry):
            p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(logo, icon)
        entry.write_text(f'[Desktop Entry]\nType=Application\nName=Local AI\nExec="{path}"\nIcon={icon}\nCategories=Utility;\n', "utf-8")
    except OSError:
        pass  # the app works without it


def unpack(archive, folder):
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            z.extractall(folder)
    else:
        with tarfile.open(archive) as t:
            t.extractall(folder, filter="data")


def get_json(url, timeout=15, headers=None, body=None):
    """GETs JSON, or POSTs body when there is one."""
    data = None if body is None else json.dumps(body).encode()
    head = {**AGENT, **({"Content-Type": "application/json"} if data else {}), **(headers or {})}
    with urllib.request.urlopen(urllib.request.Request(url, data, head), timeout=timeout) as r:
        return json.loads(r.read())


def listening(port):
    """Whether a program on this PC answers on the port. Windows takes two seconds to refuse a closed one, so this gives up
    sooner. An open one connects at once, even when its program is busy."""
    try:
        socket.create_connection(("127.0.0.1", port), 0.3).close()
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- services

class Service:
    external = False  # True for a program that the user starts and stops, which this app only talks to

    def __init__(self, name, root, cmd, port, log, env=None, bat=""):
        self.name, self.root, self.cmd, self.port = name, Path(root), cmd, port
        self.log, self.env, self.bat, self.cwd = Path(log), env, bat, self.root

    def installed(self):
        return Path(self.cmd[0]).exists()

    def processes(self):
        root = str(self.root).lower() + os.sep
        found = {}
        for p in psutil.process_iter(["exe"]):
            paths = [p.info["exe"] or ""]
            if not WIN:  # a script's exe is the Python that runs it
                try:
                    paths += p.cmdline()[:2]
                except psutil.Error:
                    pass
            if any(x.lower().startswith(root) for x in paths):
                found[p.pid] = p
        for p in list(found.values()):
            try:
                for c in p.children(recursive=True):
                    found[c.pid] = c
                parent = p.parent()
                if self.bat and parent and parent.name().lower() == "cmd.exe" \
                        and self.bat.lower() in " ".join(parent.cmdline()).lower():
                    found[parent.pid] = parent
            except psutil.Error:
                pass
        return list(found.values())

    def health(self):
        if not listening(self.port):
            return None
        try:
            return get_json(f"http://127.0.0.1:{self.port}/health", timeout=2)
        except (OSError, ValueError):
            return None

    def state(self):
        """(state, load percent); state is off, starting or ready."""
        h = self.health()
        if h and h.get("loaded", h.get("status") in (True, "ok")):
            # Another program may answer on this port. Once seen to be ours, it stays ours until it stops answering.
            self.ours = getattr(self, "ours", False) or self.external or bool(self.processes())
            return ("ready" if self.ours else "off"), None
        self.ours = False
        if h or self.processes():
            return "starting", (h or {}).get("percent")
        return "off", None

    def start(self):
        if not self.installed():
            raise Problem(f"{self.name} was not found at {self.cmd[0]}. Check settings.json.")
        for c in psutil.net_connections("tcp"):
            if c.status == psutil.CONN_LISTEN and c.laddr.port == self.port:
                raise Problem(f"Port {self.port} is already used by another program.")
        self.log.parent.mkdir(parents=True, exist_ok=True)
        if self.log.exists():
            try:
                os.replace(self.log, self.log.with_suffix(".previous.log"))
            except OSError:
                pass  # another program has it open: add to it instead
        with open(self.log, "ab") as out:
            return subprocess.Popen([str(c) for c in self.cmd], cwd=self.cwd, env=child_env(self.env),
                                    stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **DETACHED)

    def stop(self):
        for _ in range(3):
            procs = self.processes()
            if not procs:
                return
            for p in procs:
                try:
                    p.kill()
                except psutil.Error:
                    pass
            psutil.wait_procs(procs, timeout=8)
        if self.processes():
            raise Problem(f"{self.name} did not stop. Try again, or restart the PC.")


class WebUI(Service):
    """Open WebUI. It keeps the address of its AI server in its database, so a change of engine is written there."""
    known = ()
    # After each reply it asks the model for these too. A small model that thinks first can need minutes for them,
    # and the next reply has to wait.
    EXTRAS = ("ENABLE_TITLE_GENERATION", "ENABLE_TAGS_GENERATION", "ENABLE_FOLLOW_UP_GENERATION")

    def start(self):
        self.point()
        for key in self.EXTRAS:
            self.env.pop(key, None)
        if self.new():  # it saves these on its first start, and from then on only its own Settings page changes them
            self.env.update(dict.fromkeys(self.EXTRAS, "false"))
        return super().start()

    def new(self):
        """True until someone has made a login, so also after a first start that was cut short."""
        db = self.root / "data" / "webui.db"
        if not db.exists():
            return True
        try:
            con = sqlite3.connect(db, timeout=5)
            try:
                if not con.execute("select 1 from sqlite_master where type = 'table' and name = 'user'").fetchone():
                    return True
                return not con.execute('select 1 from "user" limit 1').fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            return False  # not readable: leave its settings alone

    def point(self):
        """Swaps this app's own addresses for the engine in use. Servers the user added stay as they are."""
        db, url, key = self.root / "data" / "webui.db", self.env["OPENAI_API_BASE_URL"], "openai.api_base_urls"
        if not db.exists():
            return
        try:
            con = sqlite3.connect(db, timeout=5)
            try:
                row = con.execute("select value from config where key = ?", (key,)).fetchone()
                old = json.loads(row[0]) if row else []
                new = list(dict.fromkeys(url if u.rstrip("/") in self.known else u for u in old))
                if new != old and len(new) == len(old):  # its keys are stored by position
                    con.execute("update config set value = ? where key = ?", (json.dumps(new), key))
                    con.commit()
            finally:
                con.close()
        except (sqlite3.Error, ValueError, AttributeError) as e:
            raise Problem(f"Could not point Open WebUI at the chosen engine: {e}")


def python_program(venv, name):
    return Path(venv) / (f"Scripts/{name}.exe" if WIN else f"bin/{name}")


def make_services(s, engine=None):
    """(the chosen engine's service, Open WebUI)."""
    engines = make_engines(s)
    engine = engine or engines[s["engine"] or "basalt"]
    web = Path(s["openwebui"])
    webui = WebUI("Open WebUI", web, [python_program(web / "venv", "open-webui"), "serve", "--host", "127.0.0.1",
                                      "--port", str(s["openwebui_port"])],
                    s["openwebui_port"], s.path.parent / "logs" / "openwebui.log", bat="Start Open WebUI.bat",
                    env={"DATA_DIR": str(web / "data"), "HF_HOME": str(web / "cache"),
                         "OPENAI_API_BASE_URL": engine.url,
                         "OPENAI_API_KEY": "none", "ENABLE_OLLAMA_API": "false",
                         # Only Open WebUI's own page may use it, not other sites open in the browser.
                         "CORS_ALLOW_ORIGIN": ";".join(f"http://{h}:{s['openwebui_port']}" for h in ("127.0.0.1", "localhost"))})
    webui.known = {e.url for e in engines.values()} | {e.url.replace("127.0.0.1", "localhost") for e in engines.values()}
    return engine.service, webui


class ChatBackup:
    """Saves Open WebUI's chats, logins, settings and uploaded files to one zip file, and puts them back.

    Open WebUI must be off for both, so that nothing changes halfway."""
    MARK, KEEP = "local-ai-backup.json", ("webui.db", "uploads", "vector_db")

    def __init__(self, webui):
        self.webui, self.data = webui, webui.root / "data"

    def version(self):
        """The Open WebUI version that is installed, as (1, 2, 3)."""
        name = "site-packages/open_webui-*.dist-info"
        found = next((p for lib in ("Lib", "lib/python*") for p in (self.webui.root / "venv").glob(f"{lib}/{name}")), None)
        return version_key(found.name.split("-")[1]) if found else ()

    def check(self, db):
        try:
            con = sqlite3.connect(db)
            try:
                ok = con.execute("pragma quick_check").fetchone()[0] == "ok"
                con.execute('select count(*) from "user"'), con.execute("select count(*) from chat")
            finally:
                con.close()
        except sqlite3.Error:
            ok = False
        if not ok:
            raise Problem("The chat database in it is damaged or not from Open WebUI.")

    def save(self, dest, cancel, progress=lambda *a: None):
        dest, db = Path(dest), self.data / "webui.db"
        if not db.exists():
            raise Problem("There are no chats to back up yet.")
        tmp, copy = Path(f"{dest}.part"), self.data / "webui.backup.tmp"
        try:
            old, new = sqlite3.connect(db, timeout=10), sqlite3.connect(copy)
            try:
                old.backup(new)  # includes what is still in the database's own journal
            finally:
                old.close()
                new.close()
            self.check(copy)
            files = [(copy, "webui.db")] + [(p, p.relative_to(self.data).as_posix()) for folder in self.KEEP[1:]
                                            for p in sorted((self.data / folder).rglob("*")) if p.is_file()]
            size, done = sum(p.stat().st_size for p, _ in files), 0
            if shutil.disk_usage(dest.parent).free < size + GB // 10:
                raise Problem(f"Not enough free space on {dest.anchor}.")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr(self.MARK, json.dumps({"format": 1, "open_webui": self.version()}))
                for p, name in files:
                    if cancel.is_set():
                        raise Cancelled
                    z.write(p, name)
                    done += p.stat().st_size
                    progress("Backing up", done, size)
            os.replace(tmp, dest)
        except (OSError, sqlite3.Error) as e:
            raise Problem(f"Could not save the backup: {e}")
        finally:
            for p in (tmp, copy):
                p.unlink(missing_ok=True)

    def restore(self, source, cancel):
        """Puts a backup in place. Returns the folder that now holds what was there before, or None."""
        new = self.data / "restore.tmp"
        shutil.rmtree(new, ignore_errors=True)
        try:
            try:
                with zipfile.ZipFile(source) as z:
                    mark = json.loads(z.read(self.MARK))
                    if mark["format"] != 1 or tuple(mark["open_webui"]) > self.version():
                        raise Problem("This backup is from a newer version. Update Local AI, then try again.")
                    items = [i for i in z.infolist() if i.filename != self.MARK]
                    for i in items:
                        parts = i.filename.split("/")
                        if parts[0] not in self.KEEP or ".." in parts or re.search(r'[\\:]', i.filename):
                            raise Problem("This backup has files in it that do not belong there.")
                    new.mkdir(parents=True)
                    if shutil.disk_usage(new).free < sum(i.file_size for i in items) + GB // 10:
                        raise Problem(f"Not enough free space on {new.anchor}.")
                    for i in items:
                        if cancel.is_set():
                            raise Cancelled
                        z.extract(i, new)
            except (KeyError, TypeError, ValueError, zipfile.BadZipFile):
                raise Problem("This is not a Local AI chat backup, or it is damaged.")
            self.check(new / "webui.db")
            before, moved = self.data / time.strftime("before-restore-%Y%m%d-%H%M%S"), []
            placed = []
            try:
                for name in (*self.KEEP, "webui.db-wal", "webui.db-shm"):
                    if (self.data / name).exists():
                        before.mkdir(exist_ok=True)
                        os.replace(self.data / name, before / name)
                        moved.append(name)
                for name in self.KEEP:
                    if (new / name).exists():
                        os.replace(new / name, self.data / name)
                        placed.append(name)
            except OSError:  # back to how it was
                for name in placed:
                    os.replace(self.data / name, new / name)
                for name in moved:
                    os.replace(before / name, self.data / name)
                raise
            return before if moved else None
        except OSError as e:
            raise Problem(f"Could not restore the backup: {e}")
        finally:
            shutil.rmtree(new, ignore_errors=True)


def start_all(services, cancel, say=lambda text: None):
    """Starts what is off, in order, waiting for each to be ready."""
    for svc in services:
        proc = None
        if svc.state()[0] == "off":
            say(f"Starting {svc.name}... The first time can take a few minutes.")
            proc = svc.start()
        deadline = time.time() + 1200  # a first start downloads files of its own
        while svc.state()[0] != "ready":
            if cancel.is_set():
                raise Cancelled
            if proc and proc.poll() is not None:
                raise Problem(f"{svc.name} stopped while starting. Its log shows why.")
            if time.time() > deadline:
                raise Problem(f"{svc.name} was not ready after 20 minutes. Check its log.")
            time.sleep(0.7)


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class LogTail:
    """Reads what a log file gained since the last call."""

    def __init__(self, path):
        self.path, self.pos, self.rest = Path(path), 0, b""

    def read(self):
        try:
            size = self.path.stat().st_size
            fresh = size < self.pos
            if fresh:
                self.pos, self.rest = 0, b""
            if size == self.pos:
                return fresh, []
            with open(self.path, "rb") as f:
                f.seek(max(self.pos, size - 400_000))
                data = self.rest + f.read()
                self.pos = f.tell()
        except OSError:
            return False, []
        *lines, self.rest = re.split(rb"\r\n|\n|\r", data)
        return fresh, [t for t in (ANSI.sub("", x.decode("utf-8", "replace")).rstrip() for x in lines) if t]


def hide_private(text):
    """Takes the user's name, emails, keys and sign-in codes out of a log, so it can be posted in a bug report."""
    for name in {Path.home().name, os.environ.get("USERNAME") or os.environ.get("USER") or "", platform.node()}:
        if len(name) > 2:
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", "[hidden]", text, flags=re.I)
    text = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "[email]", text)
    text = re.sub(r"\b(sk-|hf_|ghp_|github_pat_)[\w-]{8,}", r"\1[hidden]", text)
    return re.sub(r"(?i)\b(bearer\s+|(?:pair|token|password|api[_-]?key|secret)[\"']?\s*[=:]\s*[\"']?)[^\s\"',&}]+", r"\1[hidden]", text)


class CardInfo(ctypes.Structure):
    """DXGI_ADAPTER_DESC1"""
    _fields_ = [("name", ctypes.c_wchar * 128), ("ids", ctypes.c_uint32 * 4), ("own", ctypes.c_size_t),
                ("system", ctypes.c_size_t), ("shared", ctypes.c_size_t), ("luid", ctypes.c_byte * 8), ("flags", ctypes.c_uint32)]


def windows_cards():
    """[(name, bytes of its own memory)] as Windows lists the graphics cards, of any brand."""
    def call(thing, index, kinds, *args):  # a method of a COM object, by its place in the table
        table = ctypes.cast(ctypes.cast(thing, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        return ctypes.WINFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, *kinds)(table[index])(thing, *args)

    factory, found = ctypes.c_void_p(), []
    iid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le)
    if ctypes.WinDLL("dxgi").CreateDXGIFactory1(iid, ctypes.byref(factory)):
        return found
    while True:
        card, info = ctypes.c_void_p(), CardInfo()
        if call(factory, 12, (ctypes.c_uint32, ctypes.c_void_p), len(found), ctypes.byref(card)):  # EnumAdapters1
            break
        call(card, 10, (ctypes.c_void_p,), ctypes.byref(info))  # GetDesc1
        call(card, 2, ())  # Release
        found.append((info.name, info.own))
    call(factory, 2, ())
    return found


@cache
def card_memory():
    """Bytes of memory on the largest graphics card of any brand. 0 when there is none, or only one built into the processor."""
    try:
        if WIN:
            sizes = [own for _, own in windows_cards()]
        else:  # AMD's driver says it here
            sizes = [int(p.read_text()) for p in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total")]
    except (OSError, ValueError, AttributeError):
        return 0
    return max((n for n in sizes if n >= 2 * GB), default=0)


def usage():
    m = psutil.virtual_memory()
    out = {"card": card_memory(), "cpu": psutil.cpu_percent(), "ram_used": m.total - m.available, "ram_total": m.total}
    try:
        code, text = run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
                          "--format=csv,noheader,nounits"], timeout=8)
        if code == 0:
            v = [x.strip() for x in text.splitlines()[0].split(",")]
            num = lambda x: float(x) if re.fullmatch(r"[\d.]+", x) else None
            out.update(gpu=num(v[0]), vram_used=num(v[1]), vram_total=num(v[2]), temp=num(v[3]), watts=num(v[4]))
    except (OSError, subprocess.SubprocessError, IndexError):
        pass
    return out


def low_memory(free, reserve_mib):
    """"" when there is room, "low" near Basalt's limit, "full" below it, where Basalt refuses requests."""
    left = free - reserve_mib * 1024 ** 2
    return "full" if left < 0 else "low" if left < GB else ""


def biggest_programs(skip=("basalt", "system", "registry", "memcompression", "memory compression", "svchost"), count=3):
    """[(name, bytes)] of the programs using the most RAM, each with all its processes added up."""
    total = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        name = (p.info["name"] or "").removesuffix(".exe")
        if p.info["memory_info"] and name and name.lower() not in skip:
            total[name] = total.get(name, 0) + p.info["memory_info"].rss
    return sorted(total.items(), key=lambda x: -x[1])[:count]


# ---------------------------------------------------------------- downloads

def sha256(path, cancel=None, progress=None):
    h, done, total = hashlib.sha256(), 0, Path(path).stat().st_size
    with open(path, "rb") as f:
        while chunk := f.read(8 << 20):
            if cancel and cancel.is_set():
                raise Cancelled
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return h.hexdigest()


def download(url, dest, size, digest, cancel, progress=lambda phase, done, total: None):
    """Resumable download to dest; the file gets its real name only once its checksum matches."""
    dest = Path(dest)
    part = Path(str(dest) + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if shutil.disk_usage(dest.parent).free < size - have + 2 * GB:
        raise Problem(f"Not enough free space on {dest.anchor} for {size / GB:.1f} GB.")
    tries = 0
    while have < size:
        before = have
        try:
            req = urllib.request.Request(url, headers={**AGENT, "Range": f"bytes={have}-"})
            with urllib.request.urlopen(req, timeout=30) as r, open(part, "ab") as f:
                if have and r.status != 206:
                    f.truncate(0)
                    have = 0
                while chunk := r.read(1 << 20):
                    if cancel.is_set():
                        raise Cancelled
                    f.write(chunk)
                    have += len(chunk)
                    progress("Downloading", have, size)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                raise Problem("The site refused this file. It may be private, gated or removed.")
            error = e
        except (OSError, urllib.error.URLError) as e:
            error = e
        else:
            error = "the connection closed early"
        if have < size:
            tries = 0 if have > before else tries + 1
            if tries >= 6:
                raise Problem(f"The download keeps failing ({error}). Try again to continue where it stopped.")
            if cancel.wait(min(2 ** tries, 20)):
                raise Cancelled
    if sha256(part, cancel, lambda d, t: progress("Verifying", d, t)) != digest.lower():
        part.unlink()
        raise Problem("The file's checksum did not match, so it was deleted. Try the download again.")
    os.replace(part, dest)
    return dest


# ---------------------------------------------------------------- models

def parse_hf_link(link, ext=".basalt"):
    """(repo, revision, file or None) from a Hugging Face link or an owner/name."""
    link = link.strip()
    if re.fullmatch(r"[\w.-]+/[\w.-]+", link):
        return link, "main", None
    if "://" not in link:
        link = "https://" + link
    u = urllib.parse.urlparse(link)
    if u.scheme != "https" or u.hostname not in ("huggingface.co", "www.huggingface.co", "hf.co"):
        raise Problem("Use a Hugging Face link, such as https://huggingface.co/owner/model.")
    parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
    if len(parts) < 2 or parts[0] in ("datasets", "spaces") or not all(re.fullmatch(r"[\w.-]+", p) for p in parts[:2]):
        raise Problem("That link does not point to a model.")
    repo, rev, file = "/".join(parts[:2]), "main", None
    if len(parts) > 3 and parts[2] in ("blob", "resolve", "tree"):
        rev = parts[3]
        if parts[2] != "tree" and len(parts) > 4:
            file = "/".join(parts[4:])
            if not file.lower().endswith(ext):
                raise Problem(f"This engine only runs {ext} files. This link is to another format.")
    return repo, rev, file


# Models the app offers by itself, the most capable first:
# (title, what it is for, Hugging Face repo, [(file, bytes, bytes of the extra file that reads pictures)]).
# Each was run with the engine version above it, and live_test.py checks that the files are still there.
SUGGESTED = {
    "basalt": [
        ("Qwen4 35B", "Chat and code. Keeps part of the model in RAM.", "florian862-art/Qwen4-35B-A3B-STQ-Basalt", [
            ("Qwen4-35B-A3B-STQ-2.000bpw-6GB-8GB.basalt", 24484660676, 0), ("Qwen4-35B-A3B-STQ-2.500bpw-8GB.basalt", 26497926593, 0),
            ("Qwen4-35B-A3B-STQ-2.750bpw-12GB.basalt", 27504559555, 0), ("Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt", 28511192485, 0),
            ("Qwen4-35B-A3B-STQ-4.000bpw-24GB.basalt", 32537724296, 0)]),
    ],
    "llamacpp": [
        ("Gemma 4 26B", "Chat and general questions. Reads pictures.", "unsloth/gemma-4-26B-A4B-it-GGUF", [
            ("gemma-4-26B-A4B-it-UD-Q4_K_M.gguf", 16947541728, 1193058784)]),
        ("Qwen3 Coder 30B", "Made for code.", "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF", [
            ("Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf", 18556689568, 0)]),
        ("Qwen3.5 9B", "A good middle size. Reads pictures.", "unsloth/Qwen3.5-9B-GGUF", [("Qwen3.5-9B-Q4_K_M.gguf", 5680522464, 918166080)]),
        ("Qwen3.5 4B", "Small and quick. Reads pictures.", "unsloth/Qwen3.5-4B-GGUF", [
            ("Qwen3.5-4B-Q4_K_M.gguf", 2740937888, 672423616)]),
    ],
}
PART = re.compile(r"-(\d{5})-of-(\d{5})(?=\.gguf$)", re.I)


HELPER = re.compile(r"mmproj|(^|/)(mtp|dflash|dspark)[-/]", re.I)  # picture readers and drafters, not models


def list_hf_files(link, ext=".basalt"):
    """[{name, size, parts, vision}] smallest first. A model split over several files is one item, named after its first file.

    vision is the extra file that lets llama.cpp read pictures with the model, or None."""
    repo, rev, wanted = parse_hf_link(link, ext)
    q = urllib.parse.quote
    try:
        tree = get_json(f"https://huggingface.co/api/models/{repo}/tree/{q(rev, safe='')}?recursive=true")
    except urllib.error.HTTPError as e:
        raise Problem("Hugging Face has no such public model." if e.code in (401, 403, 404) else f"Hugging Face error {e.code}.")
    except (OSError, ValueError) as e:
        raise Problem(f"Could not reach Hugging Face: {e}")
    item = lambda f: {"name": Path(f["path"]).name, "size": f["size"], "sha256": f["lfs"]["oid"],
                      "url": f"https://huggingface.co/{repo}/resolve/{q(rev, safe='')}/{q(f['path'])}"}
    eyes = [item(f) for f in tree if ext == ".gguf" and re.match(r"mmproj.*\.gguf$", f["path"], re.I) and f.get("lfs")]
    # F16 runs on every card. BF16 and smaller kinds do not.
    vision = min(eyes, key=lambda f: (not re.search(r"(?<!b)f16", f["name"], re.I), f["size"]), default=None)
    files = [item(f) for f in tree if f["path"].lower().endswith(ext) and f.get("lfs") and not HELPER.search(f["path"])
             and (wanted is None or PART.sub("", f["path"]) == PART.sub("", wanted))]
    models = {}
    for f in sorted(files, key=lambda f: f["name"]):
        models.setdefault(PART.sub("", f["name"]), []).append(f)
    if not models:
        raise Problem(f"No {ext} files there. This engine cannot run other formats.")
    return sorted(({"name": p[0]["name"], "size": sum(f["size"] for f in p), "parts": p, "vision": vision} for p in models.values()),
                  key=lambda f: f["size"])


def total(f):
    """Bytes to download for a model, with the file that reads pictures."""
    return f["size"] + ((f.get("vision") or {}).get("size") or 0)


def best_file(files, vram_gb):
    """Which file to preselect: the largest one whose name is for a card of this size, else the smallest.

    Files named v4 come last: Basalt 0.12 cannot run that newer pack format."""
    def rank(i):
        name = files[i]["name"].lower()
        tiers = [int(n) for n in re.findall(r"(\d+)gb", name)]
        fits = bool(tiers) and max(tiers) <= round(vram_gb)
        return "-v4" not in name, fits, files[i]["size"] if fits else -files[i]["size"]
    return max(range(len(files)), key=rank)


def fit_warning(name, size, vram, ram):
    """Why a model may not run here, or None."""
    if not vram:
        return None
    made_for = [int(n) for n in re.findall(r"(\d+)gb", name.lower())]
    if made_for and min(made_for) > round(vram / GB):
        return f"This file is made for cards with {min(made_for)} GB, and yours has {vram / GB:.0f} GB. It may not start."
    if size > vram * 0.9 and not any(k in name.lower() for k in SPLITS_TO_RAM):
        return (f"This file is {size / GB:.1f} GB and your graphics card has {vram / GB:.0f} GB. "
                "As far as this app knows, Basalt cannot keep part of this model in RAM, so it probably will not start.")
    if size > vram + ram:
        return f"This file is {size / GB:.1f} GB, more than your graphics card and RAM together. It may be slow or not start."
    return None


def best_gguf(files, vram, ram):
    """The largest file that fits the graphics card, but at least the common Q4_K_M quality when RAM can hold the rest."""
    fits = [i for i, f in enumerate(files) if f["size"] < vram * 0.8 and not re.search(r"f16|f32", f["name"], re.I)]
    q4 = [i for i, f in enumerate(files) if "q4_k_m" in f["name"].lower() and f["size"] < vram * 0.8 + ram * 0.6]
    return max(fits + q4, key=lambda i: files[i]["size"], default=0)


class Models:
    """Basalt and its models. The other engines offer the same methods, so the window treats them alike."""
    key, name, ext = "basalt", "Basalt", ".basalt"
    about = "Fastest, for NVIDIA RTX 50 cards. Runs .basalt models."

    def __init__(self, settings):
        self.s = settings
        self.app = Path(settings["basalt_app"])
        self.dir = self.app / "models"
        self.config = self.app / "basalt_config.json"
        self.exe = self.app / "bin" / f"basalt{EXE}"
        self.url = f"http://127.0.0.1:{settings['basalt_port']}/v1"
        self.service = Service(self.name, self.app, [self.exe, "serve", "--config", "basalt_config.json"], settings["basalt_port"],
                               settings.path.parent / "logs" / "basalt.log", env=basalt_env(self.app), bat="Start Basalt.bat")

    def note_speed(self, tokens, speed):
        """Takes the speed of a reply. Returns this model's usual speed when the last two replies were far below it."""

    def prepare(self, cancel, progress=lambda *a: None, say=lambda text: None):
        """Gets what the engine needs before it starts."""

    def files(self):
        return sorted(self.dir.glob("*" + self.ext), key=lambda p: p.name.lower()) if self.dir.exists() else []

    def names(self):
        return [p.name for p in self.files()]

    def best(self, files, vram, ram):
        return best_file(files, vram / GB)

    def warning(self, f, vram, ram):
        return fit_warning(f["name"], f["size"], vram, ram)

    def fit(self, f, vram, ram):
        """How a file suits this PC: "good", "tight", "big", or "" when that is not known."""
        if not vram or not ram or "-v4" in f["name"].lower():
            return ""
        if self.warning(f, vram, ram):
            return "big"
        return "good" if f["size"] <= max(vram * 0.9, vram + ram * 0.8) else "tight"

    def sees(self, name):
        """Whether the file that reads pictures is here. Engines that need none say yes."""
        return True

    def suggestions(self, vram, ram):
        """[(title, about, repo, file, fit)] for this PC, without the ones that are too big for it."""
        out = []
        for title, about, repo, files in SUGGESTED.get(self.key, ()):
            files = [{"name": n, "size": size, "vision": {"size": extra} if extra else None} for n, size, extra in files]
            f = files[self.best(files, vram, ram)]
            fit = self.fit(f, vram, ram)
            if fit != "big":
                out.append((title, about, repo, f, fit))
        return out

    def api_name(self):
        """What other programs call the model in use, or None."""
        return self.setting("alias", "local") if self.current() else None

    def context(self):
        return self.setting("max-context", 32768)

    def for_code(self):
        """(model name in the API, its context size)"""
        return self.setting("alias", "local"), self.context()

    def read(self):
        return json.loads(self.config.read_text("utf-8-sig"))

    def current(self):
        try:
            return Path(self.read()["models"][0]["model"]).name
        except (OSError, ValueError, LookupError):
            return None

    def entry_for(self, name, old):
        """Settings for a model: the ones it last had, the current ones for a sibling, else careful defaults."""
        saved = self.s["model_entries"].get(name)
        if saved:
            return dict(saved)
        target = f"models/{name}"
        family = lambda n: n.lower().split("-uncensored")[0].split("-stq")[0].split("-nvfp4")[0]
        if old and family(Path(old["model"]).name) == family(name):
            return {**old, "model": target}
        alias = re.sub(r"[^a-z0-9.]+", "-", name.lower().removesuffix(".basalt"))[:40].strip("-")
        entry = {"model": target, "alias": alias, "gpu": 0, "max-context": 32768, "max-running": 1, "ram-reserve-mib": 2048}
        if name.lower().startswith("qwen4-35b"):
            entry.update({"kv": "int8", "drafter": "mtp", "ple-io": "direct", "vision": "dynamic"})
        return entry

    def select(self, name):
        """Puts a model in Basalt's config. The old config comes back if Basalt refuses the new one."""
        if not (self.dir / name).is_file():
            raise Problem(f"{name} is not in {self.dir}.")
        before = self.config.read_bytes()
        cfg = self.read()
        old = (cfg.get("models") or [None])[0]
        if old:
            self.s["model_entries"][Path(old["model"]).name] = old
        cfg["models"] = [self.entry_for(name, old)]
        self.apply(cfg, before)
        self.s.save()

    def setting(self, key, default):
        try:
            return self.read()["models"][0].get(key, default)
        except (OSError, ValueError, LookupError):
            return default

    def delete(self, name, in_use=False):
        """Deletes a model file for good."""
        if name == self.current():
            if in_use:
                raise Problem("This model is running. Stop it or load another one first.")
            self.forget()
        self.s["model_entries"].pop(name, None)
        self.s.save()
        try:
            for p in self.parts(name):
                p.unlink()
        except OSError as e:
            raise Problem(f"Could not delete {name}: {e.strerror}.")

    def parts(self, name):
        """Every file of a model."""
        m = PART.search(name)
        names = [PART.sub(f"-{i:05}-of-{m[2]}", name) for i in range(1, int(m[2]) + 1)] if m else [name]
        return [self.dir / n for n in names if (self.dir / n).is_file()]

    def size(self, name):
        return sum(p.stat().st_size for p in self.parts(name))

    def forget(self):
        write_json(self.config, {**self.read(), "models": []})

    def set_context(self, tokens):
        """Sets how much text the current model can hold. It counts from Basalt's next start."""
        before, cfg = self.config.read_bytes(), self.read()
        cfg["models"][0]["max-context"] = tokens
        self.apply(cfg, before)

    def apply(self, cfg, before):
        write_json(self.config, cfg)
        code, text = run([self.exe, "config", "check", self.config], cwd=self.app, timeout=60, env=basalt_env(self.app))
        if code:
            self.config.write_bytes(before)
            raise Problem(f"Basalt refused the settings for this model:\n{text[-600:]}")


def basalt_env(app):
    """Linux looks for NVIDIA's cuBLAS, kept beside Basalt, only where it is told to."""
    if WIN:
        return {}
    return {"LD_LIBRARY_PATH": os.pathsep.join(filter(None, [str(Path(app) / "bin"), os.environ.get(
        "LD_LIBRARY_PATH_ORIG" if getattr(sys, "_MEIPASS", None) else "LD_LIBRARY_PATH")]))}


class LlamaCpp(Models):
    """llama.cpp's own server. Its Vulkan build runs on NVIDIA, AMD and Intel cards, and on the processor without one."""
    key, name, ext = "llamacpp", "llama.cpp", ".gguf"
    about = "Works on most PCs, with or without a graphics card. Runs .gguf models."
    VERSION = "b13880"
    FILE = {
        "windows-x64": ("win-vulkan-x64.zip", 31274323, "7cdfd16bd222b31295d97ef27154d55a0604b097fa6231e773dd00152900b95a"),
        "linux-x64": ("ubuntu-vulkan-x64.tar.gz", 33153923, "de8998146335e3b1b3a05833e465219c067ff10b4794c3b100fe20b45f6ddb35"),
        "linux-arm64": ("ubuntu-vulkan-arm64.tar.gz", 28568935, "9f9304d0878ad8d49e4eaa488d3b3418b582b349f85d69962712630c348aa38a"),
    }[PLATFORM]

    def __init__(self, settings):
        self.s, self.root = settings, Path(settings["llamacpp"])
        self.app, self.dir, self.config = self.root / "app", self.root / "models", self.root / "config.json"
        self.exe, self.slow = self.app / f"llama-server{EXE}", 0
        self.url = f"http://127.0.0.1:{settings['basalt_port']}/v1"  # one engine runs at a time, so they share a port
        self.service = Service(self.name, self.app, [self.exe], settings["basalt_port"], settings.path.parent / "logs" / "llamacpp.log")
        self.command()

    def vision(self, name):
        """Where the picture file of a model goes. Its own name differs per model and would be the same for many."""
        return self.dir / f"{name}.mmproj"

    def sees(self, name):
        return self.vision(name).is_file()

    def parts(self, name):
        eyes = self.vision(name)
        return super().parts(name) + ([eyes] if eyes.is_file() else [])

    def files(self):
        """Whole models only: a split one counts once all its parts are here."""
        found = []
        for p in super().files():
            m = PART.search(p.name)
            if not m or int(m[1]) == 1 and len(super().parts(p.name)) == int(m[2]):
                found.append(p)
        return found

    def command(self):
        name = self.current()
        self.service.cmd = [self.exe, "-m", self.dir / (name or ""), "--alias", self.alias(), "--host", "127.0.0.1", "--port",
                            self.service.port, "-c", self.context(), "-np", "1", "--cors-origins", "localhost", "--no-ui", "--offline"]
        if name and self.sees(name):
            self.service.cmd += ["--mmproj", self.vision(name)]
            # Leave llama.cpp's --fit-target alone. A smaller one ran Qwen3.5 9B at 44 tokens/s instead of 30 on an 8 GB card, but on
            # some starts Windows then moved part of the model out of the card, and it ran at 6.

    def read(self):
        return json.loads(self.config.read_text("utf-8")) if self.config.exists() else {}

    def current(self):
        try:
            name = self.read().get("model")
        except ValueError:
            return None
        return name if name and (self.dir / name).is_file() else None

    def alias(self):
        return re.sub(r"[^a-z0-9.]+", "-", PART.sub("", self.current() or "local").lower().removesuffix(self.ext)).strip("-")

    def setting(self, key, default):
        return default

    def context(self):
        try:
            return self.read().get("context", 16384)
        except ValueError:
            return 16384

    def for_code(self):
        return self.alias(), self.context()

    def write(self, **changes):
        self.root.mkdir(parents=True, exist_ok=True)
        write_json(self.config, {**self.read(), **changes})
        self.command()

    def select(self, name):
        if name not in self.names():
            raise Problem(f"{name} is not in {self.dir}.")
        self.write(model=name)

    def forget(self):
        self.write(model=None)

    def set_context(self, tokens):
        self.write(context=tokens)

    def best(self, files, vram, ram):
        return best_gguf(files, vram, ram)

    def warning(self, f, vram, ram):
        if ram and f["size"] > vram + ram * 0.8:
            return f"This file is {f['size'] / GB:.1f} GB, more than your graphics card and free RAM can hold. It may not start."

    def fit(self, f, vram, ram):
        if not ram:
            return ""
        if self.warning(f, vram, ram):
            return "big"
        # Mixture-of-experts models stay quick with a part in RAM. Other large ones get slow.
        shares = f["size"] < 6 * GB or re.search(r"-a\d+b|gpt-oss", f["name"], re.I)
        return "good" if total(f) < vram * 0.8 + (ram * 0.6 if shares else 0) else "tight"

    def note_speed(self, tokens, speed):
        # Windows can move part of a model out of the graphics card, which makes it several times slower until it starts again.
        if tokens < 20 or not self.current():  # too short to tell
            return None
        name, best = self.current(), self.read().get("best", {})
        usual = best.get(name, 0)
        if speed > usual * 1.05:
            self.write(best={**best, name: round(speed, 1)})
        self.slow = self.slow + 1 if speed < usual * 0.4 else 0
        return usual if self.slow >= 2 else None

    def api_name(self):
        return self.alias() if self.current() else None

    def prepare(self, cancel, progress=lambda *a: None, say=lambda text: None):
        self.command()  # a picture file may have arrived since
        mark = self.root / "version.txt"
        if self.exe.exists() and mark.exists() and mark.read_text("utf-8").strip() == self.VERSION:
            return
        say("Getting llama.cpp...")
        tail, size, digest = self.FILE
        z = download(f"https://github.com/ggml-org/llama.cpp/releases/download/{self.VERSION}/llama-{self.VERSION}-bin-{tail}",
                     self.root / "llamacpp.download", size, digest, cancel, progress)
        new = self.root / "new"
        shutil.rmtree(new, ignore_errors=True)
        unpack(z, new)
        exe = next(new.rglob(self.exe.name), None)
        if not exe:
            raise Problem("The download does not look like a llama.cpp release.")
        self.service.stop()
        shutil.rmtree(self.app, ignore_errors=True)
        os.replace(exe.parent, self.app)
        shutil.rmtree(new, ignore_errors=True)
        z.unlink()
        mark.write_text(self.VERSION, "utf-8")


class ExternalService(Service):
    """Ollama or Strata: the user's own copy. It has no log here, and Stop leaves it running."""
    external = True

    def __init__(self, name, port, engine, log):
        super().__init__(name, log.parent, [], port, log)
        self.engine = engine

    def installed(self):
        return True

    def processes(self):
        return []

    def health(self):
        try:
            if not listening(self.port):
                raise OSError("nothing is running there")
            self.engine.look()
            return {"status": True}
        except (OSError, ValueError, LookupError, TypeError):
            self.engine.models = []
            return None

    def start(self):
        raise Problem(f"{self.name} is not running on port {self.port}. Open it{self.engine.hint}, then try again.")

    def stop(self):
        try:
            self.engine.unload()
        except (OSError, ValueError):
            pass


class Ollama(Models):
    """A copy of Ollama that the user installed."""
    key, name, ext = "ollama", "Ollama", None
    about = "Uses the Ollama you already have, with its models. Add models in Ollama itself."
    hint = ""

    def __init__(self, settings):
        self.s, self.models = settings, []
        port = settings[f"{self.key}_port"]
        self.base = f"http://127.0.0.1:{port}"
        self.url = self.base + "/v1"
        self.service = ExternalService(self.name, port, self, settings.path.parent / "logs" / f"{self.key}.log")

    def look(self):
        """Reads the models it has now. Models that run on Ollama's servers are left out."""
        self.models = [m["name"] for m in get_json(self.base + "/api/tags", timeout=2)["models"]
                       if not (m.get("remote_host") or m.get("remote_model")) and "embed" not in m["name"]]

    def names(self):
        return list(self.models)

    def files(self):
        return []

    def current(self):
        names = self.models
        return self.s["ollama_model"] if self.s["ollama_model"] in names else names[0] if names else None

    def api_name(self):
        return self.current()

    def select(self, name):
        self.s.data["ollama_model"] = name
        self.s.save()

    def setting(self, key, default):
        return default

    def context(self):
        return None

    def for_code(self):
        name = self.current()
        if not name:
            raise Problem("Ollama has no local models yet. Add one in Ollama first.")
        get_json(self.base + "/api/generate", 600, body={"model": name})  # loads it, which settles its context size
        loaded = {m["name"]: m.get("context_length") or 4096 for m in get_json(self.base + "/api/ps")["models"]}
        context = loaded.get(name, 4096)
        if context < 16384:
            raise Problem(f"Ollama gives this model only {context // 1024}K of context, too little for coding. Raise the context "
                          "length in Ollama's settings to 32K or more, then try again.")
        return name, context

    def unload(self):
        for m in get_json(self.base + "/api/ps", timeout=3)["models"]:
            if m["name"] == self.current():
                get_json(self.base + "/api/generate", body={"model": m["name"], "keep_alive": 0})


class Strata(Ollama):
    """A copy of Strata that the user installed. It serves the one model chosen in its own window."""
    key, name = "strata", "Strata"
    about = "Uses the Strata you already have, with the model that is open in it."
    hint = " and load a model"

    def look(self):
        if not get_json(self.base + "/health", timeout=2).get("loaded", True):
            raise OSError("no model is loaded")
        found = get_json(self.base + "/v1/models", timeout=2)["data"]
        self.models = [m["id"] for m in found]
        self.size_now = next((m[k] for m in found[:1] for k in ("context_length", "max_model_len") if m.get(k)), 32768)

    def current(self):
        return self.models[0] if self.models else None

    def select(self, name):
        pass

    def for_code(self):
        self.look()
        return self.current(), self.size_now

    def unload(self):
        pass


ENGINES = (Models, LlamaCpp, Ollama, Strata)


def make_engines(s):
    return {e.key: e(s) for e in ENGINES}


# ---------------------------------------------------------------- coding with OpenCode

class CodeService(Service):
    def health(self):
        try:
            return {"status": bool(self.ask("info", timeout=2)["version"])}
        except (OSError, ValueError, LookupError):
            return None

    def ask(self, path, body=None, timeout=15):
        login = base64.b64encode(f"opencode:{self.env['OPENCODE_PASSWORD']}".encode()).decode()
        return get_json(f"http://127.0.0.1:{self.port}/api/{path}", timeout, {"Authorization": f"Basic {login}"}, body)


class Coder:
    """OpenCode, a coding assistant with its own page, using only the model on this PC.

    It keeps its settings and history in its own folder, apart from any OpenCode you installed yourself."""
    VERSION = "2.7.0"
    FILE = {
        "windows-x64": (".zip", 132624136, "f4c6984bf4c2a1992ddaba521ffb6d2010928257b625a73c503f7f793c0dd7fa"),
        "linux-x64": (".tar.gz", 131118988, "da3079ad0a80fa2c4c751ac5a14e1d6f7877f2529cbc417a039fe563e7171c60"),
        "linux-arm64": (".tar.gz", 128954484, "15ed34ebf68256a86b808ccbd99d32e9ab654186487c06d8199acb662edb498a"),
    }[PLATFORM]

    def __init__(self, settings, models):
        self.s, self.models, self.root = settings, models, Path(settings["opencode"])
        self.exe = self.root / "bin" / f"opencode{EXE}"
        self.key = self.root / "password.txt"
        port = settings["opencode_port"]
        self.service = CodeService(
            "OpenCode", self.root, [self.exe, "serve", "--hostname", "127.0.0.1", "--port", str(port)], port,
            settings.path.parent / "logs" / "opencode.log",
            env={"OPENCODE_PASSWORD": self.key.read_text("utf-8").strip() if self.key.exists() else secrets.token_urlsafe(32),
                 **{f"XDG_{k.upper()}_HOME": str(self.root / k) for k in ("data", "config", "state", "cache")}})

    def current(self):
        """Whether this version is installed."""
        mark = self.root / "version.txt"
        return self.exe.exists() and mark.exists() and mark.read_text("utf-8").strip() == self.VERSION

    def install(self, cancel, progress=lambda *a: None, say=lambda text: None):
        say("Getting OpenCode...")
        tail, size, digest = self.FILE
        z = download(f"https://github.com/anomalyco/opencode/releases/download/v{self.VERSION}/opencode-{PLATFORM}{tail}",
                     self.root / "opencode.download", size, digest, cancel, progress)
        say("Unpacking OpenCode...")
        self.service.stop()
        self.exe.parent.mkdir(parents=True, exist_ok=True)
        new = self.root / "new"
        shutil.rmtree(new, ignore_errors=True)
        unpack(z, new)
        os.replace(new / self.exe.name, self.exe)
        shutil.rmtree(new, ignore_errors=True)
        (self.root / "version.txt").write_text(self.VERSION, "utf-8")
        z.unlink()

    def configure(self):
        """Points OpenCode at the model in use. It asks before it edits, runs or fetches anything."""
        if not self.key.exists():
            self.root.mkdir(parents=True, exist_ok=True)
            self.key.touch(0o600)
            self.key.write_text(self.service.env["OPENCODE_PASSWORD"], "utf-8")
        engine, (name, context) = self.models, self.models.for_code()
        folder = self.root / "config" / "opencode"
        folder.mkdir(parents=True, exist_ok=True)
        rule = lambda action, effect: {"action": action, "resource": "*", "effect": effect}
        write_json(folder / "opencode.json", {
            "$schema": "https://opencode.ai/config.json",
            "model": f"{engine.key}/{name}",
            "update": "disable",
            "providers": {engine.key: {
                "name": f"{engine.name} (this PC)",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": engine.url, "apiKey": "none"},
                "models": {name: {"name": (engine.current() or name).removesuffix(engine.ext or ""), "capabilities": {"tools": True},
                                  "limit": {"context": context, "output": min(32000, context // 4)}}}}},
            # Without this, OpenCode also offers models that run on other companies' servers.
            "policies": [rule("provider.use", "deny"), {"action": "provider.use", "resource": engine.key, "effect": "allow"}],
            "permissions": [rule("*", "ask"), *(rule(a, "allow") for a in ("read", "glob", "grep", "question", "subagent"))],
        })

    def check_folder(self, folder):
        folder = Path(folder)
        if not folder.is_dir():
            raise Problem(f"{folder} does not exist any more. Choose another folder.")
        if folder.parent == folder or folder.resolve() == Path.home().resolve():
            raise Problem("Choose the folder of one project, not a whole drive or your user folder.")
        return folder

    def remember(self, folder):
        old = [f for f in self.s["code_folders"] if f.lower() != str(folder).lower()]
        self.s.data["code_folders"] = [str(folder), *old][:6]
        self.s.save()

    def link(self, folder):
        """A page for a new session in folder. The link signs the browser in once and stops working after 5 minutes."""
        session = self.service.ask("session", {"location": {"directory": str(folder)}})["data"]["id"]
        code = self.service.ask("pair", {})["code"]
        return f"http://127.0.0.1:{self.service.port}/?session={session}#pair={code}"


# ---------------------------------------------------------------- Basalt updates and first setup

def uv_env(uv):
    return {"UV_CACHE_DIR": str(uv.parent / "cache"), "UV_PYTHON_INSTALL_DIR": str(uv.parent / "python"),
            "UV_LINK_MODE": "copy"}


def find_release(folder):
    """The top folder of an unpacked Basalt release."""
    exe = next((p for p in Path(folder).rglob(f"basalt{EXE}") if p.parent.name == "bin" and p.is_file()), None)
    if not exe:
        raise Problem("The download does not look like a Basalt release.")
    return exe.parent.parent


def version_key(tag):
    return tuple(int(n) for n in re.findall(r"\d+", tag)[:3])


class Updater:
    KEEP = ("models", "basalt_config.json", "basalt_config.totals.json")

    def __init__(self, settings, service):
        self.app, self.uv, self.service = Path(settings["basalt_app"]), Path(settings["uv"]), service
        self.root = self.app.parent

    def installed(self):
        code, text = run([self.app / "bin" / f"basalt{EXE}", "--version"], timeout=30, env=basalt_env(self.app))
        m = re.search(r"v?\d+\.\d+\.\d+", text)
        if code or not m:
            raise Problem("Could not read the installed Basalt version.")
        return m.group(0)

    def latest(self):
        try:
            r = get_json(f"https://api.github.com/repos/{BASALT_REPO}/releases/latest")
        except (OSError, ValueError) as e:
            raise Problem(f"Could not reach GitHub: {e}")
        for a in r["assets"]:
            if a["name"].endswith((f"{PLATFORM}.zip", f"{PLATFORM}.tar.gz")) and (a.get("digest") or "").startswith("sha256:"):
                return {"tag": r["tag_name"], "notes": (r.get("body") or "").strip(), "url": a["browser_download_url"],
                        "size": a["size"], "sha256": a["digest"][7:]}
        raise Problem("The newest release has no file for this system with a checksum.")

    def verify(self, tag):
        exe, env = self.app / "bin" / f"basalt{EXE}", basalt_env(self.app)
        code, text = run([exe, "--version"], timeout=30, env=env)
        if code or version_key(tag) != version_key(re.search(r"\d+\.\d+\.\d+|$", text).group(0)):
            raise Problem(f"The new version did not start: {text[-300:]}")
        for args in (["config", "check", "basalt_config.json"], ["doctor", "--config", "basalt_config.json"]):
            code, text = run([exe, *args], cwd=self.app, timeout=120, env=env)
            if code:
                raise Problem(f"Basalt's own check failed:\n{text[-800:]}")

    def install(self, rel, cancel, progress=lambda *a: None, say=lambda text: None):
        """Swaps in a release. Models and settings move over; any failure puts the old version back."""
        work = self.root / "update"
        shutil.rmtree(work, ignore_errors=True)
        backup = self.root / "app-previous"
        try:
            z = download(rel["url"], work / "basalt.download", rel["size"], rel["sha256"], cancel, progress)
            say("Unpacking...")
            unpack(z, work / "x")
            new = find_release(work / "x")
            for dll in (self.app / "bin").glob("cublas*.dll" if WIN else "libcublas*.so*"):
                if not (new / "bin" / dll.name).exists():
                    shutil.copy2(dll, new / "bin" / dll.name)
            if cancel.is_set():
                raise Cancelled
            say("Installing...")
            self.service.stop()
            if backup.exists():
                shutil.rmtree(backup)
            os.rename(self.app, backup)
            try:
                os.rename(new, self.app)
                self.carry(backup, self.app)
                say("Setting up Basalt's Python parts...")
                code, text = run([self.uv, "sync"], cwd=self.app, timeout=900, env=uv_env(self.uv))
                if code:
                    raise Problem(f"Python setup failed:\n{text[-600:]}")
                say("Checking the new version...")
                self.verify(rel["tag"])
            except BaseException as e:
                say("Putting the old version back...")
                self.roll_back(backup)
                if isinstance(e, Problem):
                    raise Problem(f"The update did not work, so your old version is back.\n\n{e}")
                raise
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def carry(self, src, dst):
        for name in self.KEEP:
            if (src / name).exists():
                if (dst / name).is_dir():
                    os.rename(dst / name, dst / (name + ".release"))
                os.replace(src / name, dst / name)

    def roll_back(self, backup):
        if self.app.exists():
            self.carry(self.app, backup)
            failed = self.root / "app-failed"
            shutil.rmtree(failed, ignore_errors=True)
            os.rename(self.app, failed)
            os.rename(backup, self.app)
            shutil.rmtree(failed, ignore_errors=True)
        else:
            os.rename(backup, self.app)


class SelfUpdate:
    """Updates this program. A running program can be renamed, so the new one takes its place at once."""
    ASSET = "LocalAI.exe" if WIN else f"LocalAI-{PLATFORM}.tar.gz"

    def __init__(self, version, exe=None):
        self.version = version
        self.exe = Path(exe) if exe else Path(sys.executable) if getattr(sys, "frozen", False) else None
        self.old = self.exe and self.exe.with_name(f"{self.exe.stem}.old{self.exe.suffix}")

    def latest(self):
        """The newest release when it is newer than this one, else None."""
        try:
            r = get_json(f"https://api.github.com/repos/{APP_REPO}/releases/latest")
        except (OSError, ValueError) as e:
            raise Problem(f"Could not reach GitHub: {e}")
        if version_key(r["tag_name"]) <= version_key(self.version):
            return None
        for a in r["assets"]:
            if a["name"] == self.ASSET and (a.get("digest") or "").startswith("sha256:"):
                return {"tag": r["tag_name"], "url": a["browser_download_url"], "size": a["size"], "sha256": a["digest"][7:],
                        "page": r["html_url"]}
        return None  # its file for this system is still being built

    def install(self, rel, cancel, progress=lambda *a: None, say=lambda text: None):
        new = self.exe.with_name(f"{self.exe.stem}.new{self.exe.suffix}")
        got = download(rel["url"], new if WIN else new.with_name("LocalAI.download"), rel["size"], rel["sha256"], cancel, progress)
        if not WIN:
            with tarfile.open(got) as t, t.extractfile("LocalAI") as src, open(new, "wb") as dst:
                shutil.copyfileobj(src, dst)
            new.chmod(0o755)
            got.unlink()
        say("Checking the new version...")
        try:
            code, _ = run([new, "--check"], timeout=60)
        except (OSError, subprocess.SubprocessError):
            code = 1
        if code:
            new.unlink()
            raise Problem("The new version did not start here, so nothing was changed.")
        self.old.unlink(missing_ok=True)
        os.rename(self.exe, self.old)
        try:
            os.rename(new, self.exe)
        except OSError:
            os.rename(self.old, self.exe)
            raise

    def restart(self):
        subprocess.Popen([str(self.exe), "--updated"], cwd=self.exe.parent, env=child_env(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **DETACHED)

    def clean(self):
        """Removes the version before this one. It can stay locked for a moment after it closes."""
        for _ in range(20):
            try:
                self.old and self.old.unlink(missing_ok=True)
                return
            except OSError:
                time.sleep(0.5)


class Installer:
    """First setup: the chosen engine, uv and Open WebUI, each skipped when it is already there."""
    UV, CUBLAS = {
        "windows-x64": (("x86_64-pc-windows-msvc.zip", 15809813, "4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f"),
                        ("windows-x86_64", ".zip", 382834265, "4519f1f5e6db7659b2b586cdfbdffa27a1f67366b47f62adbf31a41b8c088ee8")),
        "linux-x64": (("x86_64-unknown-linux-gnu.tar.gz", 17300110, "5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9"),
                      ("linux-x86_64", ".tar.xz", 803143824, "ac479efa183ae2e7913b4fe13299ad5c093613b525f88e55433d9c7ffda04ed1")),
        "linux-arm64": (("aarch64-unknown-linux-gnu.tar.gz", 16372297, "8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef"),
                        ("linux-sbsa", ".tar.xz", 1025022508, "098ae392605094a4eefef012fe39b1dabdb8df9e92639e1d997c946d6f1b3d20")),
    }[PLATFORM]
    LIBS = ("cublas64_13.dll", "cublasLt64_13.dll") if WIN else ("libcublas.so.13", "libcublasLt.so.13")

    def __init__(self, settings, updater, engine=None):
        self.s, self.updater, self.engine = settings, updater, engine or Models(settings)
        self.app, self.uv, self.web = Path(settings["basalt_app"]), Path(settings["uv"]), Path(settings["openwebui"])

    def check_pc(self):
        try:
            code, text = run(["nvidia-smi", "--query-gpu=name,compute_cap,driver_version", "--format=csv,noheader"], timeout=15)
        except (OSError, subprocess.SubprocessError):
            code, text = 1, ""
        if code or not text:
            raise Problem("No NVIDIA graphics card or driver was found. Basalt needs an RTX 50-series (Blackwell) card.")
        name, cap, driver = [x.strip() for x in text.splitlines()[0].split(",")]
        if float(cap) < 12:
            raise Problem(f"Basalt needs an RTX 50-series (Blackwell) card. This PC has a {name}.")
        if int(driver.split(".")[0]) < 580:
            raise Problem(f"Your NVIDIA driver ({driver}) is too old. Install version 580 or newer, then try again.")
        if not WIN and version_key(platform.libc_ver()[1] or "0") < (2, 38):
            raise Problem("Basalt needs Ubuntu 24.04 or newer.")
        return name

    def can_run_basalt(self):
        try:
            return bool(self.check_pc())
        except (Problem, ValueError):
            return False

    def get_cublas(self, archive, folder):
        """Takes the two libraries that Basalt loads out of NVIDIA's package."""
        if WIN:
            with zipfile.ZipFile(archive) as z:
                for lib in self.LIBS:
                    member = next(n for n in z.namelist() if n.endswith(("/bin/x64/" + lib, "/bin/" + lib)))
                    with z.open(member) as src, open(folder / lib, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
            return
        with tarfile.open(archive) as t:  # each library is a link to the file with its full version
            for m in t:
                lib = next((x for x in self.LIBS if re.fullmatch(re.escape(x) + r"(\.\d+)+", Path(m.name).name)), None)
                if lib and m.isfile():
                    with t.extractfile(m) as src, open(folder / lib, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
        if not all((folder / lib).exists() for lib in self.LIBS):
            raise Problem("NVIDIA's package does not hold the cuBLAS files that Basalt needs.")

    def install(self, cancel, progress=lambda *a: None, say=lambda text: None):
        basalt_wanted = self.engine.key == "basalt"
        if basalt_wanted:
            self.check_pc()
        self.web.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.web).free < 8 * GB:
            raise Problem(f"Setup needs 8 GB free in {self.web.parent}, plus room for a model (up to 25 GB).")
        work = self.web.parent / "setup"

        def fetch(item, name):
            if cancel.is_set():
                raise Cancelled
            say(f"Getting {name}...")
            z = work / f"{name}.download"
            return z if z.exists() else download(item[0], z, item[1], item[2], cancel, progress)

        def sync(args, cwd, what):
            if cancel.is_set():
                raise Cancelled
            say(what)
            code, text = run([self.uv, *args], cwd=cwd, timeout=3600, env=uv_env(self.uv))
            if code:
                raise Problem(f"Setup stopped: {what}\n{text[-600:]}")
        if not self.uv.exists():
            tail, size, digest = self.UV
            unpack(fetch((f"https://github.com/astral-sh/uv/releases/download/0.14.0/uv-{tail}", size, digest), "uv"), work / "uv")
            self.uv.parent.mkdir(parents=True, exist_ok=True)
            os.replace(next(p for p in (work / "uv").rglob(self.uv.name) if p.is_file()), self.uv)
        self.engine.prepare(cancel, progress, say)
        if basalt_wanted:
            self.install_basalt(fetch, sync, work, say)
        if not python_program(self.web / "venv", "open-webui").exists():
            for d in ("data", "cache"):
                (self.web / d).mkdir(parents=True, exist_ok=True)
            sync(["venv", "--allow-existing", "--python", "3.12", "venv"], self.web, "Preparing Open WebUI...")
            # Its default download on Linux adds gigabytes of graphics card files that Open WebUI does not need.
            cpu = [] if WIN else ["--torch-backend", "cpu"]
            sync(["pip", "install", "--python", python_program(self.web / "venv", "python"), *cpu, "open-webui"], self.web,
                 "Installing Open WebUI (about 2 GB, a few minutes)...")
        shutil.rmtree(work, ignore_errors=True)
        self.s.save()

    def install_basalt(self, fetch, sync, work, say):
        if not (self.app / "bin" / f"basalt{EXE}").exists():
            rel = self.updater.latest()
            basalt = fetch((rel["url"], rel["size"], rel["sha256"]), f"Basalt {rel['tag']}")
            system, tail, size, digest = self.CUBLAS
            cublas = fetch((f"https://developer.download.nvidia.com/compute/cuda/redist/libcublas/{system}/"
                            f"libcublas-{system}-13.11.0.59-archive{tail}", size, digest), "NVIDIA cuBLAS")
            say("Unpacking...")
            shutil.rmtree(work / "x", ignore_errors=True)
            unpack(basalt, work / "x")
            new = find_release(work / "x")
            self.get_cublas(cublas, new / "bin")
            self.app.parent.mkdir(parents=True, exist_ok=True)
            os.rename(new, self.app)
        (self.app / "models").mkdir(exist_ok=True)
        if not (self.app / "basalt_config.json").exists():
            write_json(self.app / "basalt_config.json", {"version": 2, "models": [], "server": {"port": self.s["basalt_port"]}})
        if not (self.app / ".venv" / "pyvenv.cfg").exists():
            sync(["sync"], self.app, "Setting up Basalt...")