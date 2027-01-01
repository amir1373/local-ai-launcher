"""Local AI: a small window that sets up, runs and updates Basalt and Open WebUI."""
import ctypes
import queue
import re
import sys
import threading
import time
import tkinter as tk
import webbrowser
from collections import deque
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk
from PIL import Image

import core
from core import GB, Cancelled, Problem

VERSION = "0.2.0"
TITLE = "Local AI"
BG, SIDE, CARD, FIELD, LINE = "#0f1115", "#14171d", "#191d25", "#232833", "#272d39"
TEXT, DIM, FAINT = "#eceef3", "#98a1b3", "#667085"
BLUE, BLUE_HOVER, GREEN, AMBER, RED = "#3b76f6", "#2f63d8", "#35c98a", "#f0b429", "#ff6f6f"
MAX_LINES = 3000
CONTEXTS = {f"{n}K": n * 1024 for n in (16, 32, 64, 128, 256)}
STATE_TEXT = {"ready": "Running", "starting": "Starting", "off": "Off"}
STATE_COLOR = {"ready": GREEN, "starting": AMBER, "off": FAINT}


def asset(name):
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "assets" / name


def font(size=13, weight="normal", family="Segoe UI"):
    return ctk.CTkFont(family, size, weight)


def label(parent, text="", size=13, color=TEXT, weight="normal", **kw):
    return ctk.CTkLabel(parent, text=text, font=font(size, weight), text_color=color, height=0, **kw)


def button(parent, text, command, primary=False, **kw):
    colors = dict(fg_color=BLUE, hover_color=BLUE_HOVER, text_color="#ffffff") if primary else \
        dict(fg_color=FIELD, hover_color=LINE, text_color=TEXT)
    return ctk.CTkButton(parent, text=text, command=command, font=font(13, "bold"), corner_radius=8,
                         **{"height": 34, "width": 92, "text_color_disabled": FAINT, **colors, **kw})


def card(parent, **kw):
    return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=12, border_width=1, border_color=LINE, **kw)


class Meter(ctk.CTkFrame):
    """A name, a value, and the last two minutes as a graph."""

    def __init__(self, parent, name):
        super().__init__(parent, fg_color=CARD, corner_radius=12, border_width=1, border_color=LINE)
        label(self, name, 12, DIM).pack(anchor="w", padx=14, pady=(11, 0))
        self.value = label(self, "--", 17, weight="bold")
        self.value.pack(anchor="w", padx=14, pady=(2, 4))
        self.graph = tk.Canvas(self, height=34, width=10, bg=CARD, highlightthickness=0)
        self.graph.pack(fill="both", expand=True, padx=10, pady=(0, 9))
        self.past = deque(maxlen=60)

    def set(self, text, share, warn=0.9):
        self.value.configure(text=text)
        self.past.append(min(max(share or 0, 0), 1))
        g, w, h = self.graph, self.graph.winfo_width(), self.graph.winfo_height()
        color = AMBER if self.past[-1] >= warn else BLUE
        g.delete("all")
        g.create_line(0, h - 1, w, h - 1, fill=LINE)
        if len(self.past) > 1:
            step = w / (self.past.maxlen - 1)
            x0 = w - step * (len(self.past) - 1)
            line = [(x0 + i * step, h - 2 - v * (h - 5)) for i, v in enumerate(self.past)]
            fill = "#3a3320" if color == AMBER else "#1c2b4d"
            g.create_polygon([(x0, h - 1), *line, (w, h - 1)], fill=fill, outline="")
            g.create_line(line, fill=color, width=2, joinstyle="round")


class App(ctk.CTk):
    def __init__(self, settings=None, autostart=False):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)
        self.title(TITLE)
        self.geometry("920x640")
        self.minsize(780, 540)
        self.iconbitmap(asset("icon.ico"))
        self.s = settings or core.Settings()
        self.basalt, self.webui = self.services = core.make_services(self.s)
        self.models = core.Models(self.s)
        self.updater = core.Updater(self.s, self.basalt)
        self.installer = core.Installer(self.s, self.updater)
        self.events, self.cancel = queue.Queue(), threading.Event()
        self.busy, self.closing, self.states, self.stats = None, False, {}, {}
        self.found, self.release, self.speed, self.choice = [], None, None, tk.IntVar(value=0)
        self.build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        threading.Thread(target=self.watch, daemon=True).start()
        self.after(100, self.pump)
        self.after(300, self.tail)
        if self.basalt.installed():
            self.after(1500, lambda: self.check_update(quiet=True))
        if autostart:
            self.after(600, self.start_all)

    # ------------------------------------------------------------ layout

    def build(self):
        side = ctk.CTkFrame(self, fg_color=SIDE, corner_radius=0, width=196)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.pack(fill="x", padx=18, pady=(20, 22))
        self.logo = ctk.CTkImage(Image.open(asset("logo.png")), size=(30, 30))
        ctk.CTkLabel(brand, text="", image=self.logo).pack(side="left")
        label(brand, TITLE, 16, weight="bold").pack(side="left", padx=(10, 0))
        self.nav, self.pages = {}, {}
        for name in ("Home", "Models", "Logs", "Updates"):
            b = ctk.CTkButton(side, text=name, anchor="w", height=36, corner_radius=8, font=font(13), fg_color="transparent",
                              hover_color=FIELD, text_color=DIM, command=lambda n=name: self.show(n))
            b.pack(fill="x", padx=12, pady=2)
            self.nav[name] = b
        label(side, f"Version {VERSION}", 11, FAINT).pack(side="bottom", anchor="w", padx=20, pady=(4, 16))
        self.dots = {}
        for svc in reversed(self.services):
            row = ctk.CTkFrame(side, fg_color="transparent")
            row.pack(side="bottom", fill="x", padx=20, pady=3)
            dot = label(row, "\u25cf", 11, FAINT)
            dot.pack(side="left")
            label(row, svc.name, 12, DIM).pack(side="left", padx=(7, 0))
            state = label(row, "Off", 12, FAINT)
            state.pack(side="right")
            self.dots[svc.name] = dot, state

        main = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        main.pack(side="left", fill="both", expand=True)
        foot = ctk.CTkFrame(main, fg_color="transparent", height=46)
        foot.pack(side="bottom", fill="x", padx=24, pady=(0, 8))
        foot.pack_propagate(False)
        self.status = label(foot, "Ready.", 12, DIM, anchor="w")
        self.status.pack(side="left")
        self.b_cancel = button(foot, "Cancel", self.cancel.set, height=28, width=72)
        self.bar = ctk.CTkProgressBar(foot, width=150, height=6, fg_color=FIELD, progress_color=BLUE)
        self.body = ctk.CTkFrame(main, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=24, pady=(20, 6))
        for name, make in (("Home", self.home_page), ("Models", self.models_page), ("Logs", self.logs_page),
                           ("Updates", self.updates_page)):
            page = self.pages[name] = ctk.CTkFrame(self.body, fg_color="transparent")
            label(page, name, 22, weight="bold").pack(anchor="w", pady=(0, 14))
            make(page)
        self.show("Home")

    def show(self, name):
        for n, page in self.pages.items():
            page.pack_forget()
            self.nav[n].configure(fg_color=FIELD if n == name else "transparent", text_color=TEXT if n == name else DIM)
        self.pages[name].pack(fill="both", expand=True)

    def home_page(self, page):
        hero = card(page)
        hero.pack(fill="x", pady=(0, 14))
        text = ctk.CTkFrame(hero, fg_color="transparent")
        text.pack(side="left", fill="x", expand=True, padx=18, pady=16)
        self.hero = label(text, "Checking...", 16, weight="bold", anchor="w")
        self.hero.pack(anchor="w")
        self.hero_sub = label(text, "", 12, DIM, anchor="w", justify="left", wraplength=330)
        self.hero_sub.pack(anchor="w", pady=(4, 0))
        self.b_chat = button(hero, "Open chat", self.open_chat, width=100)
        self.b_chat.pack(side="right", padx=(0, 18))
        self.b_main = button(hero, "Start", self.main_action, True, width=100)
        self.b_main.pack(side="right", padx=8)
        self.warning = ctk.CTkFrame(page, fg_color="#2b2415", corner_radius=12, border_width=1, border_color="#5a4716")
        self.warning_text = label(self.warning, "", 12, AMBER, anchor="w", justify="left", wraplength=620)
        self.warning_text.pack(anchor="w", padx=18, pady=12)
        self.grid_box = grid = ctk.CTkFrame(page, fg_color="transparent")
        grid.pack(fill="both", expand=True)
        self.meters = {}
        for i, name in enumerate(("Graphics card", "Graphics memory", "Graphics temperature", "Processor", "System memory",
                                  "Last reply speed")):
            m = self.meters[name] = Meter(grid, name)
            m.grid(row=i // 3, column=i % 3, sticky="nsew", padx=((0, 8), (4, 4), (8, 0))[i % 3], pady=(0, 12))
            grid.columnconfigure(i % 3, weight=1, uniform="m")
            grid.rowconfigure(i // 3, weight=1, uniform="r")

    def models_page(self, page):
        top = card(page)
        top.pack(fill="x", pady=(0, 14))
        label(top, "Model in use", 13, weight="bold").pack(anchor="w", padx=18, pady=(14, 8))
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(0, 16))
        self.pick = self.menu(row, ["No models yet"])
        self.pick.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.b_load = button(row, "Load", self.load_model, True)
        self.b_load.pack(side="left")
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(0, 16))
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left")
        label(text, "Context size").pack(anchor="w")
        label(text, "How much of a chat the model can hold. Larger uses more memory.", 12, DIM).pack(anchor="w", pady=(2, 0))
        self.b_context = button(row, "Apply", self.set_context)
        self.b_context.pack(side="right")
        self.context = self.menu(row, list(CONTEXTS), width=100)
        self.context.pack(side="right", padx=(0, 10))
        add = card(page)
        add.pack(fill="both", expand=True)
        label(add, "Add a model from a link", 13, weight="bold").pack(anchor="w", padx=18, pady=(14, 2))
        label(add, "Paste a Hugging Face page that has .basalt files.", 12, DIM).pack(anchor="w", padx=18, pady=(0, 8))
        row = ctk.CTkFrame(add, fg_color="transparent")
        row.pack(fill="x", padx=18)
        self.link = ctk.CTkEntry(row, height=34, corner_radius=8, fg_color=FIELD, border_color=LINE, border_width=1,
                                 text_color=TEXT, font=font(12), placeholder_text="https://huggingface.co/owner/model",
                                 placeholder_text_color=FAINT)
        self.link.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.link.bind("<Return>", lambda e: self.find_files())
        self.b_find = button(row, "Find files", self.find_files)
        self.b_find.pack(side="left")
        foot = ctk.CTkFrame(add, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=18, pady=(6, 16))
        self.b_get = button(foot, "Download and load", self.get_model, True, width=150)
        self.b_get.pack(side="right")
        self.list = ctk.CTkScrollableFrame(add, fg_color="transparent", scrollbar_button_color=LINE,
                                           scrollbar_button_hover_color=FAINT)
        self.list.pack(fill="both", expand=True, padx=(12, 8), pady=(8, 0))
        self.refresh_models()

    def menu(self, parent, values, **kw):
        return ctk.CTkOptionMenu(parent, values=values, height=34, corner_radius=8, fg_color=FIELD, button_color=FIELD,
                                 button_hover_color=LINE, dropdown_fg_color=FIELD, dropdown_hover_color=LINE, text_color=TEXT,
                                 font=font(12), dropdown_font=font(12), dynamic_resizing=False, anchor="w", **kw)

    def log_box(self, parent, family="Consolas"):
        box = ctk.CTkTextbox(parent, fg_color=CARD, text_color="#cfd5e1", corner_radius=12, border_width=1, border_color=LINE,
                             font=font(12, family=family), wrap="word", state="disabled", scrollbar_button_color=LINE,
                             scrollbar_button_hover_color=FAINT)
        box.tag_config("bad", foreground=RED)
        box.tag_config("warn", foreground=AMBER)
        return box

    def logs_page(self, page):
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x", pady=(0, 10))
        names = [s.name for s in self.services]
        pick = ctk.CTkSegmentedButton(row, values=names, command=self.show_log, font=font(12), fg_color=CARD, height=32,
                                      selected_color=FIELD, selected_hover_color=FIELD, unselected_color=CARD,
                                      unselected_hover_color=LINE, text_color=TEXT, corner_radius=8)
        pick.pack(side="left")
        button(row, "Copy", self.copy_log, height=32, width=70).pack(side="right")
        for svc in self.services:
            svc.box, svc.tail = self.log_box(page), core.LogTail(svc.log)
        pick.set(names[0])
        self.show_log(names[0])

    def show_log(self, name):
        for svc in self.services:
            svc.box.pack_forget()
            if svc.name == name:
                svc.box.pack(fill="both", expand=True)
                svc.box.see("end")
                self.log_shown = svc

    def copy_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.log_shown.box.get("1.0", "end-1c"))
        self.status.configure(text=f"Copied the {self.log_shown.name} log.")

    def updates_page(self, page):
        top = card(page)
        top.pack(fill="x", pady=(0, 14))
        text = ctk.CTkFrame(top, fg_color="transparent")
        text.pack(side="left", padx=18, pady=16)
        self.version = label(text, "Basalt", 16, weight="bold")
        self.version.pack(anchor="w")
        self.version_sub = label(text, "Not checked yet.", 12, DIM)
        self.version_sub.pack(anchor="w", pady=(4, 0))
        self.b_update = button(top, "Update", self.update_basalt, True)
        self.b_update.pack(side="right", padx=(0, 18))
        self.b_check = button(top, "Check now", self.check_update, width=100)
        self.b_check.pack(side="right", padx=8)
        label(page, "Release notes", 13, DIM, "bold").pack(anchor="w", pady=(0, 8))
        self.notes = self.log_box(page, "Segoe UI")
        self.notes.pack(fill="both", expand=True)

    # ------------------------------------------------------------ background work

    def watch(self):
        while not self.closing:
            try:
                states = {s.name: s.state() for s in self.services}
                u = core.usage()
                u["low"] = ""
                if states[self.basalt.name][0] == "ready":
                    u["reserve"] = self.models.setting("ram-reserve-mib", 2048)
                    u["low"] = core.low_memory(u["ram_total"] - u["ram_used"], u["reserve"])
                    if u["low"]:
                        u["top"] = core.biggest_programs()
                self.events.put(lambda st=states, u=u: self.draw(st, u))
            except Exception as e:
                self.say(f"Could not read usage: {e}")
            time.sleep(1.5 if any(s[0] != "off" for s in self.states.values()) else 3)

    def pump(self):
        while True:
            try:
                job = self.events.get_nowait()
            except queue.Empty:
                break
            job()
        self.after(100, self.pump)

    def say(self, text):
        self.events.put(lambda: self.status.configure(text=text))

    def progress(self, phase, done, total):
        now = time.time()
        if phase != self.p_phase:
            self.p_phase, self.p_start, self.p_from, self.p_last = phase, now, done, 0
        if now - self.p_last > 0.5 or done == total:
            self.p_last = now
            rate = (done - self.p_from) / max(now - self.p_start, 0.1)
            left = f", about {max(1, round((total - done) / rate / 60))} min left" if rate > 1000 and done < total else ""
            text = f"{phase}: {done / GB:.2f} of {total / GB:.2f} GB{left}"

            def draw():
                self.status.configure(text=text)
                if self.busy:
                    self.bar.pack(side="right", padx=(0, 14))
                    self.bar.set(done / total)
            self.events.put(draw)

    def work(self, name, job, done=None, cancellable=False):
        """Runs job off the UI thread, one at a time; done(result) runs back on it."""
        if self.busy:
            return
        self.busy = name
        self.cancel.clear()
        self.p_phase = None
        if cancellable:
            self.b_cancel.pack(side="right")
        self.buttons()

        def finish(result, error):
            self.busy = None
            self.b_cancel.pack_forget()
            self.bar.pack_forget()
            self.buttons()
            if isinstance(error, Cancelled):
                self.status.configure(text=f"{name} cancelled.")
            elif error:
                self.status.configure(text=f"{name} failed.")
                messagebox.showerror(TITLE, str(error), parent=self)
            elif done:
                done(result)

        def body():
            result = error = None
            try:
                result = job()
            except Exception as e:
                error = e
            self.events.put(lambda: finish(result, error))
        threading.Thread(target=body, daemon=True).start()

    # ------------------------------------------------------------ drawing

    def draw(self, states, u):
        self.states, self.stats = states, u
        for name, (state, percent) in states.items():
            dot, text = self.dots[name]
            dot.configure(text_color=STATE_COLOR[state])
            more = f" {percent:.0f}%" if isinstance(percent, (int, float)) else ""
            text.configure(text=STATE_TEXT[state] + more, text_color=DIM if state != "off" else FAINT)
        m = self.meters
        m["Processor"].set(f"{u['cpu']:.0f}%", u["cpu"] / 100, 0.95)
        m["System memory"].set(f"{u['ram_used'] / GB:.1f} of {u['ram_total'] / GB:.0f} GB", u["ram_used"] / u["ram_total"])
        if u.get("vram_total"):
            m["Graphics card"].set(f"{u['gpu'] or 0:.0f}%", (u["gpu"] or 0) / 100, 1.1)
            m["Graphics memory"].set(f"{u['vram_used'] / 1024:.1f} of {u['vram_total'] / 1024:.0f} GB",
                                     u["vram_used"] / u["vram_total"], 0.97)
            watts = f"  {u['watts']:.0f} W" if u.get("watts") else ""
            m["Graphics temperature"].set(f"{u['temp'] or 0:.0f} \u00b0C{watts}", (u["temp"] or 0) / 100, 0.85)
        m["Last reply speed"].set(f"{self.speed:.0f} tokens/s" if self.speed else "--", (self.speed or 0) / 120, 1.1)
        self.warn_memory(u)
        self.buttons()

    def warn_memory(self, u):
        if not u["low"]:
            self.warning.pack_forget()
            return
        free, limit = (u["ram_total"] - u["ram_used"]) / GB, u["reserve"] / 1024
        top = ", ".join(f"{name} {size / GB:.1f} GB" for name, size in u["top"])
        start = f"Out of memory: {free:.1f} GB free. Basalt refuses messages" if u["low"] == "full" else \
            f"Memory is low: {free:.1f} GB free. Basalt refuses messages"
        self.warning_text.configure(text=f"{start} below {limit:.0f} GB. Close something you don't need. Using the most: {top}.",
                                    text_color=RED if u["low"] == "full" else AMBER)
        if not self.warning.winfo_manager():
            self.warning.pack(fill="x", pady=(0, 14), before=self.grid_box)

    def mode(self):
        """What the main button does now: setup, model, start or stop."""
        if not all(s.installed() for s in self.services):
            return "setup"
        if any(s[0] != "off" for s in self.states.values()):
            return "stop"
        return "start" if self.models.current() else "model"

    def buttons(self):
        mode = self.mode()
        ready = self.states and all(s[0] == "ready" for s in self.states.values())
        title, sub, action = {
            "setup": ("Welcome", "Set up installs Basalt and Open WebUI in this folder. It needs an RTX 50-series card and "
                                 "about 8 GB of space.", "Set up"),
            "model": ("Add a model", "Everything is installed. Next, download a model to run.", "Add model"),
            "start": ("Ready to start", self.models.current() or "", "Start"),
            "stop": ("Running" if ready else "Partly running", self.models.current() or "", "Stop"),
        }[mode]
        if self.busy == "Start":
            title = "Starting..."
        elif self.busy == "Setup":
            title, sub = "Setting up...", "This can take several minutes. You can keep using your PC."
        self.hero.configure(text=title)
        self.hero_sub.configure(text=sub)
        stop = mode == "stop"
        self.b_main.configure(text=action, hover_color=LINE if stop else BLUE_HOVER)
        def on(b, ok):
            primary = b in (self.b_load, self.b_get, self.b_update) or b is self.b_main and not stop
            b.configure(state="normal" if ok else "disabled", fg_color=BLUE if primary and ok else FIELD)
        on(self.b_main, not self.busy or self.busy == "Start" and stop)
        on(self.b_chat, self.states.get(self.webui.name, ("off",))[0] == "ready")
        for b in (self.b_load, self.b_find, self.b_check):
            on(b, not self.busy and mode != "setup")
        on(self.b_context, not self.busy and self.models.current())
        on(self.b_get, not self.busy and self.found)
        on(self.b_update, not self.busy and self.release)

    def tail(self):
        for svc in self.services:
            fresh, lines = svc.tail.read()
            box = svc.box
            if not (fresh or lines):
                continue
            follow = box.yview()[1] > 0.99
            box.configure(state="normal")
            if fresh:
                box.delete("1.0", "end")
            for line in lines:
                hit = re.search(r"\btg=\d+\s+([\d.]+)t/s", line)
                if hit and svc is self.basalt:
                    self.speed = float(hit.group(1))
                low = line.lower()
                tag = "bad" if re.search(r"\b(error|critical|traceback)\b", low) and "no error" not in low \
                    else "warn" if "warn" in low else None
                box.insert("end", line + "\n", tag)
            extra = int(box.index("end-1c").split(".")[0]) - MAX_LINES
            if extra > 0:
                box.delete("1.0", f"{extra + 1}.0")
            box.configure(state="disabled")
            if follow:
                box.see("end")
        self.after(500, self.tail)

    # ------------------------------------------------------------ actions

    def main_action(self):
        {"setup": self.set_up, "model": lambda: self.show("Models"), "start": self.start_all, "stop": self.stop_all}[self.mode()]()

    def set_up(self):
        if messagebox.askokcancel(TITLE, f"This downloads Basalt, NVIDIA cuBLAS and Open WebUI from their official sites into\n"
                                         f"{self.installer.app.parent.parent}\n\nEach has its own license. Continue?", parent=self):
            self.work("Setup", lambda: self.installer.install(self.cancel, self.progress, self.say),
                      lambda _: (self.status.configure(text="Setup is done. Add a model next."), self.show("Models"),
                                 self.check_update(True)), True)

    def start_all(self):
        def ready(_):
            self.status.configure(text="Running.")
            if self.s["open_browser"]:
                self.open_chat()
        self.work("Start", lambda: core.start_all(self.services, self.cancel, self.say), ready)

    def stop_all(self, then=None):
        if self.busy == "Start":
            self.cancel.set()
            self.after(200, lambda: self.stop_all(then))
            return

        def job():
            self.say("Stopping...")
            for svc in reversed(self.services):
                svc.stop()
        self.work("Stop", job, lambda _: (self.status.configure(text="Stopped."), then and then()))

    def open_chat(self):
        webbrowser.open(f"http://127.0.0.1:{self.webui.port}")

    def refresh_models(self):
        names, now = [p.name for p in self.models.files()], self.models.current()
        self.pick.configure(values=names or ["No models yet"])
        self.pick.set(now if now in names else names[0] if names else "No models yet")
        self.context.set(f"{self.models.setting('max-context', 32768) // 1024}K")

    def set_context(self):
        tokens = int(self.context.get().removesuffix("K")) * 1024

        def job():
            self.models.set_context(tokens)
            if self.basalt.state()[0] == "off":
                return f"Context size is {tokens // 1024}K from the next start."
            self.say("Restarting Basalt with the new context size...")
            self.basalt.stop()
            core.start_all([self.basalt], self.cancel, self.say)
            return f"Context size is now {tokens // 1024}K."
        self.work("Context size", job, lambda text: (self.refresh_models(), self.status.configure(text=text)), True)

    def load_model(self, name=None):
        name = name or self.pick.get()
        if not (self.models.dir / name).is_file():
            return

        def job():
            if name != self.models.current():
                self.models.select(name)
            self.say("Starting Basalt with this model...")
            self.basalt.stop()
            core.start_all(self.services, self.cancel, self.say)
        self.work("Load model", job, lambda _: (self.refresh_models(), self.status.configure(text=f"Loaded {name}.")), True)

    def find_files(self):
        link = self.link.get()

        def show(files):
            self.found = files
            self.choice.set(core.best_file(files, (self.stats.get("vram_total") or 0) / 1024))
            for w in self.list.winfo_children():
                w.destroy()
            for i, f in enumerate(files):
                ctk.CTkRadioButton(self.list, text=f"{f['name']}   {f['size'] / GB:.1f} GB", value=i, variable=self.choice,
                                   font=font(12), text_color=TEXT, fg_color=BLUE, hover_color=BLUE_HOVER, border_color=FAINT,
                                   radiobutton_width=18, radiobutton_height=18).pack(anchor="w", pady=5)
            self.status.configure(text=f"Found {len(files)} file{'s' * (len(files) != 1)}. Pick one to download.")
            self.buttons()
        self.work("Search", lambda: core.list_hf_files(link), show)

    def get_model(self):
        f = self.found[self.choice.get()]
        warning = core.fit_warning(f["name"], f["size"], (self.stats.get("vram_total") or 0) * 1024 ** 2,
                                   self.stats.get("ram_total", 0))
        if warning and not messagebox.askyesno(TITLE, warning + "\n\nDownload it anyway?", default="no", parent=self):
            return
        dest = self.models.dir / f["name"]
        if dest.exists():
            return self.load_model(f["name"])
        self.work("Download", lambda: core.download(f["url"], dest, f["size"], f["sha256"], self.cancel, self.progress),
                  lambda _: (self.refresh_models(), self.load_model(f["name"])), True)

    def check_update(self, quiet=False):
        if self.busy:
            return

        def show(r):
            have, rel = r
            newer = core.version_key(rel["tag"]) > core.version_key(have)
            self.release = rel if newer else None
            self.version.configure(text=f"Basalt {have}")
            self.version_sub.configure(text=f"{rel['tag']} is available." if newer else "You have the newest version.",
                                       text_color=AMBER if newer else DIM)
            self.nav["Updates"].configure(text="Updates  \u25cf" if newer else "Updates")
            self.notes.configure(state="normal")
            self.notes.delete("1.0", "end")
            notes = re.sub(r"(?m)^#+\s*|\*\*|`", "", rel["notes"]) or "No release notes."
            self.notes.insert("end", f"{rel['tag']}\n\n{notes}")
            self.notes.configure(state="disabled")
            self.buttons()
            if newer or not quiet:
                self.status.configure(text=f"Basalt {rel['tag']} is available." if newer else "Basalt is up to date.")
        job = lambda: (self.updater.installed(), self.updater.latest())
        if quiet:
            def body():
                try:
                    r = job()
                    self.events.put(lambda: show(r))
                except Exception:
                    pass
            threading.Thread(target=body, daemon=True).start()
        else:
            self.work("Update check", job, show)

    def update_basalt(self):
        rel = self.release
        if not messagebox.askyesno(TITLE, f"Update Basalt to {rel['tag']}?\n\nBasalt will stop during the update. Your models and "
                                          "settings stay, and the old version comes back if the new one fails.", parent=self):
            return
        running = self.states.get(self.basalt.name, ("off",))[0] != "off"

        def job():
            self.updater.install(rel, self.cancel, self.progress, self.say)
            if running:
                core.start_all([self.basalt], self.cancel, self.say)
        self.work("Update", job, lambda _: (self.status.configure(text=f"Updated to {rel['tag']}."), self.check_update(True)))

    def close(self):
        if self.busy in ("Update", "Stop"):
            messagebox.showinfo(TITLE, f"{self.busy} is still running. Close the window when it is done.", parent=self)
            return
        if self.busy in ("Setup", "Download") and not messagebox.askyesno(
                TITLE, f"{self.busy} is still running. Stop it and close? It continues where it left off next time.", parent=self):
            return
        if any(s[0] != "off" for s in self.states.values()):
            answer = messagebox.askyesnocancel(TITLE, "Stop the model and Open WebUI too?\n\nYes: stop them and free the memory.\n"
                                                      "No: close this window and leave them running.", parent=self)
            if answer is None:
                return
            if answer:
                self.cancel.set()
                return self.stop_when_free()
        self.quit_now()

    def stop_when_free(self):
        if self.busy:
            self.after(200, self.stop_when_free)
        else:
            self.stop_all(self.quit_now)

    def quit_now(self):
        self.closing = True
        self.cancel.set()
        self.destroy()


def main():
    if "--stop" in sys.argv:
        for svc in reversed(core.make_services(core.Settings())):
            svc.stop()
        return
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW(None, False, "LocalAI-single-window")
    if ctypes.get_last_error() == 183:
        hwnd = ctypes.windll.user32.FindWindowW(None, TITLE)
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        return
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LocalAI.Launcher")
    try:
        App(autostart="--start" in sys.argv).mainloop()
    except Problem as e:
        messagebox.showerror(TITLE, str(e))


if __name__ == "__main__":
    main()
