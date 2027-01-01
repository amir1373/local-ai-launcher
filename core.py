"""Everything Local AI does that is not drawing: services, usage, models and updates."""
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import psutil

NO_WINDOW = 0x08000000
NEW_GROUP = 0x00000200
GB = 1024 ** 3
AGENT = {"User-Agent": "local-ai-launcher"}
BASALT_REPO = "jesdga95/basalt"
# Families whose experts Basalt can keep in system RAM, so the file may be larger than the card.
SPLITS_TO_RAM = ("qwen4", "qwen3.8-flash", "qwen3.6-35b", "flash-next", "deepseek", "hy4", "ernie")


class Cancelled(Exception):
    pass


class Problem(Exception):
    """An error whose text is meant for the user."""


def home_dir():
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


class Settings:
    """settings.json beside the program. Basalt and OpenWebUI live in this folder, or beside it if they already do."""

    def __init__(self, path=None):
        self.home = home_dir()
        self.path = Path(path) if path else self.home / "settings.json"
        drive = self.home.parent if (self.home.parent / "Basalt" / "app").exists() else self.home
        self.data = {
            "basalt_app": str(drive / "Basalt" / "app"),
            "uv": str(drive / "Basalt" / "uv" / "uv.exe"),
            "openwebui": str(drive / "OpenWebUI"),
            "basalt_port": 8080,
            "openwebui_port": 3000,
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
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env.update(extra or {})
    return env


def run(cmd, cwd=None, timeout=600, env=None):
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, env=child_env(env), stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout, creationflags=NO_WINDOW)
    return p.returncode, p.stdout.decode("utf-8", "replace").strip()


def get_json(url, timeout=15):
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=timeout) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------- services

class Service:
    def __init__(self, name, root, cmd, port, log, env=None, bat=""):
        self.name, self.root, self.cmd, self.port = name, Path(root), cmd, port
        self.log, self.env, self.bat = Path(log), env, bat

    def installed(self):
        return Path(self.cmd[0]).exists()

    def processes(self):
        root = str(self.root).lower() + os.sep
        found = {}
        for p in psutil.process_iter(["exe"]):
            if (p.info["exe"] or "").lower().startswith(root):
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
        try:
            return get_json(f"http://127.0.0.1:{self.port}/health", timeout=2)
        except (OSError, ValueError):
            return None

    def state(self):
        """(state, load percent); state is off, starting or ready."""
        h = self.health()
        if h and h.get("loaded", h.get("status") is True):
            return "ready", None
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
            return subprocess.Popen([str(c) for c in self.cmd], cwd=self.root, env=child_env(self.env),
                                    stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                    creationflags=NO_WINDOW | NEW_GROUP)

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
            raise Problem(f"{self.name} did not stop. Try again, or end it in Task Manager.")


def make_services(s):
    logs = s.path.parent / "logs"
    app, web = Path(s["basalt_app"]), Path(s["openwebui"])
    basalt = Service("Basalt", app, [app / "bin" / "basalt.exe", "serve", "--config", "basalt_config.json"],
                     s["basalt_port"], logs / "basalt.log", bat="Start Basalt.bat")
    webui = Service("Open WebUI", web, [web / "venv" / "Scripts" / "open-webui.exe", "serve", "--host", "127.0.0.1",
                                        "--port", str(s["openwebui_port"])],
                    s["openwebui_port"], logs / "openwebui.log", bat="Start Open WebUI.bat",
                    env={"DATA_DIR": str(web / "data"), "HF_HOME": str(web / "cache"),
                         "OPENAI_API_BASE_URL": f"http://127.0.0.1:{s['basalt_port']}/v1",
                         "OPENAI_API_KEY": "none", "ENABLE_OLLAMA_API": "false",
                         # Only Open WebUI's own page may use it, not other sites open in the browser.
                         "CORS_ALLOW_ORIGIN": ";".join(f"http://{h}:{s['openwebui_port']}" for h in ("127.0.0.1", "localhost"))})
    return basalt, webui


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


def usage():
    m = psutil.virtual_memory()
    out = {"cpu": psutil.cpu_percent(), "ram_used": m.total - m.available, "ram_total": m.total}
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

def parse_hf_link(link):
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
            if not file.lower().endswith(".basalt"):
                raise Problem("Basalt only runs .basalt files. This link is to another format.")
    return repo, rev, file


def list_hf_files(link):
    repo, rev, wanted = parse_hf_link(link)
    q = urllib.parse.quote
    try:
        tree = get_json(f"https://huggingface.co/api/models/{repo}/tree/{q(rev, safe='')}?recursive=true")
    except urllib.error.HTTPError as e:
        raise Problem("Hugging Face has no such public model." if e.code in (401, 403, 404) else f"Hugging Face error {e.code}.")
    except (OSError, ValueError) as e:
        raise Problem(f"Could not reach Hugging Face: {e}")
    files = [{"name": Path(f["path"]).name, "size": f["size"], "sha256": f["lfs"]["oid"],
              "url": f"https://huggingface.co/{repo}/resolve/{q(rev, safe='')}/{q(f['path'])}"}
             for f in tree if f["path"].lower().endswith(".basalt") and f.get("lfs") and wanted in (None, f["path"])]
    if not files:
        raise Problem("No .basalt files there. Basalt cannot run GGUF or safetensors models.")
    return sorted(files, key=lambda f: f["size"])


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
    if size > vram * 0.9 and not any(k in name.lower() for k in SPLITS_TO_RAM):
        return (f"This file is {size / GB:.1f} GB and your graphics card has {vram / GB:.0f} GB. "
                "As far as this app knows, Basalt cannot keep part of this model in RAM, so it probably will not start.")
    if size > vram + ram:
        return f"This file is {size / GB:.1f} GB, more than your graphics card and RAM together. It may be slow or not start."
    return None


class Models:
    def __init__(self, settings):
        self.s = settings
        self.app = Path(settings["basalt_app"])
        self.dir = self.app / "models"
        self.config = self.app / "basalt_config.json"

    def files(self):
        return sorted(self.dir.glob("*.basalt"), key=lambda p: p.name.lower()) if self.dir.exists() else []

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

    def set_context(self, tokens):
        """Sets how much text the current model can hold. It counts from Basalt's next start."""
        before, cfg = self.config.read_bytes(), self.read()
        cfg["models"][0]["max-context"] = tokens
        self.apply(cfg, before)

    def apply(self, cfg, before):
        write_json(self.config, cfg)
        code, text = run([self.app / "bin" / "basalt.exe", "config", "check", self.config], cwd=self.app, timeout=60)
        if code:
            self.config.write_bytes(before)
            raise Problem(f"Basalt refused the settings for this model:\n{text[-600:]}")


# ---------------------------------------------------------------- Basalt updates and first setup

def uv_env(uv):
    return {"UV_CACHE_DIR": str(uv.parent / "cache"), "UV_PYTHON_INSTALL_DIR": str(uv.parent / "python"),
            "UV_LINK_MODE": "copy"}


def find_release(folder):
    """The top folder of an unpacked Basalt release."""
    exe = next(Path(folder).rglob("basalt.exe"), None)
    if not exe or exe.parent.name != "bin":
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
        code, text = run([self.app / "bin" / "basalt.exe", "--version"], timeout=30)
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
            if a["name"].endswith("windows-x64.zip") and (a.get("digest") or "").startswith("sha256:"):
                return {"tag": r["tag_name"], "notes": (r.get("body") or "").strip(), "url": a["browser_download_url"],
                        "size": a["size"], "sha256": a["digest"][7:]}
        raise Problem("The newest release has no Windows file with a checksum.")

    def verify(self, tag):
        exe = self.app / "bin" / "basalt.exe"
        code, text = run([exe, "--version"], timeout=30)
        if code or version_key(tag) != version_key(re.search(r"\d+\.\d+\.\d+|$", text).group(0)):
            raise Problem(f"The new version did not start: {text[-300:]}")
        for args in (["config", "check", "basalt_config.json"], ["doctor", "--config", "basalt_config.json"]):
            code, text = run([exe, *args], cwd=self.app, timeout=120)
            if code:
                raise Problem(f"Basalt's own check failed:\n{text[-800:]}")

    def install(self, rel, cancel, progress=lambda *a: None, say=lambda text: None):
        """Swaps in a release. Models and settings move over; any failure puts the old version back."""
        work = self.root / "update"
        shutil.rmtree(work, ignore_errors=True)
        backup = self.root / "app-previous"
        try:
            z = download(rel["url"], work / "basalt.zip", rel["size"], rel["sha256"], cancel, progress)
            say("Unpacking...")
            with zipfile.ZipFile(z) as f:
                f.extractall(work / "x")
            new = find_release(work / "x")
            for dll in (self.app / "bin").glob("cublas*.dll"):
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


class Installer:
    """First setup: uv, Basalt, NVIDIA's cuBLAS and Open WebUI, each skipped when it is already there."""
    UV = ("https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip", 15809813,
          "4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f")
    CUBLAS = ("https://developer.download.nvidia.com/compute/cuda/redist/libcublas/windows-x86_64/"
              "libcublas-windows-x86_64-13.11.0.59-archive.zip", 382834265,
              "4519f1f5e6db7659b2b586cdfbdffa27a1f67366b47f62adbf31a41b8c088ee8")
    DLLS = ("cublas64_13.dll", "cublasLt64_13.dll")

    def __init__(self, settings, updater):
        self.s, self.updater = settings, updater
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
        return name

    def install(self, cancel, progress=lambda *a: None, say=lambda text: None):
        self.check_pc()
        self.app.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.app.parent).free < 8 * GB:
            raise Problem(f"Setup needs 8 GB free on {self.app.anchor}, plus room for a model (often 25 GB).")
        work = self.app.parent / "setup"

        def fetch(item, name):
            if cancel.is_set():
                raise Cancelled
            say(f"Getting {name}...")
            z = work / f"{name}.zip"
            return z if z.exists() else download(item[0], z, item[1], item[2], cancel, progress)

        def sync(args, cwd, what):
            if cancel.is_set():
                raise Cancelled
            say(what)
            code, text = run([self.uv, *args], cwd=cwd, timeout=3600, env=uv_env(self.uv))
            if code:
                raise Problem(f"Setup stopped: {what}\n{text[-600:]}")
        if not self.uv.exists():
            with zipfile.ZipFile(fetch(self.UV, "uv")) as z:
                self.uv.parent.mkdir(parents=True, exist_ok=True)
                (work / "uv.exe").write_bytes(z.read(next(n for n in z.namelist() if n.endswith("uv.exe"))))
            os.replace(work / "uv.exe", self.uv)
        if not (self.app / "bin" / "basalt.exe").exists():
            rel = self.updater.latest()
            basalt = fetch((rel["url"], rel["size"], rel["sha256"]), f"Basalt {rel['tag']}")
            cublas = fetch(self.CUBLAS, "NVIDIA cuBLAS")
            say("Unpacking...")
            shutil.rmtree(work / "x", ignore_errors=True)
            with zipfile.ZipFile(basalt) as z:
                z.extractall(work / "x")
            new = find_release(work / "x")
            with zipfile.ZipFile(cublas) as z:
                for dll in self.DLLS:
                    member = next(n for n in z.namelist() if n.endswith("/bin/x64/" + dll) or n.endswith("/bin/" + dll))
                    with z.open(member) as src, open(new / "bin" / dll, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
            os.rename(new, self.app)
        (self.app / "models").mkdir(exist_ok=True)
        if not (self.app / "basalt_config.json").exists():
            write_json(self.app / "basalt_config.json", {"version": 2, "models": [], "server": {"port": self.s["basalt_port"]}})
        if not (self.app / ".venv" / "pyvenv.cfg").exists():
            sync(["sync"], self.app, "Setting up Basalt...")
        if not (self.web / "venv" / "Scripts" / "open-webui.exe").exists():
            for d in ("data", "cache"):
                (self.web / d).mkdir(parents=True, exist_ok=True)
            sync(["venv", "--allow-existing", "--python", "3.12", "venv"], self.web, "Preparing Open WebUI...")
            sync(["pip", "install", "--python", self.web / "venv" / "Scripts" / "python.exe", "open-webui"], self.web,
                 "Installing Open WebUI (about 2 GB, a few minutes)...")
        shutil.rmtree(work, ignore_errors=True)
        self.s.save()