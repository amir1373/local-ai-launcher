"""Local AI: a small window that sets up and runs a local AI model, a chat page and a coding assistant."""
import queue
import re
import sys
import threading
import time
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

import core
from core import GB, WIN, Cancelled, Problem

if WIN:
    import tray
else:
    import tray_linux as tray

VERSION = "0.6.2"
TITLE = "Local AI"
BG, SIDE, CARD, FIELD, LINE = "#0f1115", "#14171d", "#191d25", "#232833", "#272d39"
TEXT, DIM, FAINT = "#eceef3", "#98a1b3", "#667085"
SANS, MONO = ("Segoe UI", "Consolas") if WIN else ("Ubuntu", "Ubuntu Mono")
BLUE, BLUE_HOVER, GREEN, AMBER, RED = "#3b76f6", "#2f63d8", "#35c98a", "#f0b429", "#ff6f6f"
MAX_LINES = 3000
CONTEXTS = {f"{n}K": n * 1024 for n in (16, 32, 64, 128, 256)}
FIT = {"good": ("Fits your PC", GREEN), "tight": ("Tight, may be slow", AMBER), "big": ("Too big", RED), "": ("", FAINT)}
STATE_TEXT = {"ready": "Running", "starting": "Starting", "off": "Off"}
STATE_COLOR = {"ready": GREEN, "starting": AMBER, "off": FAINT}


def asset(name):
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "assets" / name


def font(size=13, weight="normal", family=SANS):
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
    def __init__(self, settings=None, autostart=False, hidden=False):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)
        self.title(TITLE)
        self.geometry("920x640")
        self.minsize(780, 540)
        if WIN:
            self.iconbitmap(asset("icon.ico"))
        else:
            self.icon = tk.PhotoImage(file=asset("logo.png"))
            self.iconphoto(True, self.icon)
        self.s = settings or core.Settings()
        self.self_update, self.new_app = core.SelfUpdate(VERSION), None
        self.events, self.cancel, self.wake = queue.Queue(), threading.Event(), threading.Event()
        self.busy, self.closing, self.stats, self.choice = None, False, {}, tk.IntVar(value=0)
        self.load()
        self.protocol("WM_DELETE_WINDOW", self.close)
        threading.Thread(target=self.watch, daemon=True).start()
        self.after(100, self.pump)
        self.after(300, self.tail)
        self.after(1500, lambda: self.check_update(quiet=True))
        threading.Thread(target=self.self_update.clean, daemon=True).start()
        later = lambda f: lambda: self.events.put(f)
        self.tray = tray.Tray(asset("icon.ico"), TITLE, later(self.reveal), lambda: self.tray_menu(later))
        if hidden and self.tray.shown:
            self.withdraw()
        if autostart:
            self.after(600, self.start_all)

    def load(self):
        """Makes the services for the chosen engine, and the pages that show them."""
        engines = core.make_engines(self.s)
        self.basalt = engines["basalt"]
        self.updater = core.Updater(self.s, self.basalt.service)
        if not self.s["engine"]:
            fits = self.basalt.service.installed() or core.Installer(self.s, self.updater).can_run_basalt()
            self.s.data["engine"] = "basalt" if fits else "llamacpp"
        self.engine = engines.get(self.s["engine"])
        if not self.engine:
            raise Problem(f"settings.json names an unknown engine: {self.s['engine']}")
        self.services = core.make_services(self.s, self.engine)
        self.webui = self.services[1]
        self.installer = core.Installer(self.s, self.updater, self.engine)
        self.coder = core.Coder(self.s, self.engine)
        self.backup = core.ChatBackup(self.webui)
        self.states, self.listed = {}, None
        self.found, self.release, self.speed, self.usual, self.measured = [], None, None, None, False
        for w in self.winfo_children():
            w.destroy()
        for timer in self.dead_timers():
            self.tk.call("after", "cancel", timer)
        self.everything = *self.services, self.coder.service
        self.build()

    def dead_timers(self):
        """Timers of widgets that are gone. A new widget can get the name such a timer calls, and would then be called in its place."""
        call, items = self.tk.call, self.tk.splitlist
        return [t for t in items(call("after", "info"))
                if not items(call("info", "commands", items(items(call("after", "info", t))[0])[0]))]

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
        self.nav, self.pages, self.get_buttons, self.connect = {}, {}, [], {}
        for name in ("Home", "Models", "Code", "Logs", "Updates", "Settings"):
            b = ctk.CTkButton(side, text=name, anchor="w", height=36, corner_radius=8, font=font(13), fg_color="transparent",
                              hover_color=FIELD, text_color=DIM, command=lambda n=name: self.show(n))
            b.pack(fill="x", padx=12, pady=2)
            self.nav[name] = b
        label(side, f"Version {VERSION}", 11, FAINT).pack(side="bottom", anchor="w", padx=20, pady=(4, 16))
        self.dots = {}
        for svc in reversed(self.everything):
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
        for name, make in (("Home", self.home_page), ("Models", self.models_page), ("Code", self.code_page),
                           ("Logs", self.logs_page), ("Updates", self.updates_page), ("Settings", self.settings_page)):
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
        self.hero_sub = label(text, "", 12, DIM, anchor="w", justify="left", wraplength=290)
        self.hero_sub.pack(anchor="w", pady=(4, 0))
        self.b_code = button(hero, "Code", lambda: self.show("Code"), width=80)
        self.b_code.pack(side="right", padx=(0, 18))
        self.b_chat = button(hero, "Open chat", self.open_chat, width=100)
        self.b_chat.pack(side="right", padx=(0, 8))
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
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(14, 12))
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left")
        label(text, "Engine", 13, weight="bold").pack(anchor="w")
        label(text, self.engine.about, 12, DIM).pack(anchor="w", pady=(2, 0))
        self.engine_pick = self.menu(row, [e.name for e in core.ENGINES], width=130, command=self.switch_engine)
        self.engine_pick.set(self.engine.name)
        self.engine_pick.pack(side="right")
        label(top, "Model in use", 13, weight="bold").pack(anchor="w", padx=18, pady=(0, 8))
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(0, 16))
        self.pick = self.menu(row, ["No models yet"])
        self.pick.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.b_load = button(row, "Load", self.load_model, True)
        self.b_load.pack(side="left")
        self.b_delete = button(row, "Delete", self.delete_model, width=76)
        row = ctk.CTkFrame(top, fg_color="transparent")
        if not self.engine.service.external:
            self.b_delete.pack(side="left", padx=(8, 0))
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
        if not self.engine.service.external:
            add.pack(fill="both", expand=True)
        label(add, "Add a model", 13, weight="bold").pack(anchor="w", padx=18, pady=(14, 2))
        label(add, f"Pick a suggestion, or paste a Hugging Face page that has {self.engine.ext} files.", 12, DIM).pack(anchor="w", padx=18, pady=(0, 8))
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
        foot.pack(side="bottom", fill="x", padx=18, pady=(6, 14))
        label(foot, "Sizes are downloads. The fit is an estimate.", 12, FAINT).pack(side="left")
        self.b_get = button(foot, "Download and load", self.get_model, True, width=150)
        self.b_back = button(foot, "Suggestions", self.show_suggestions, width=110)
        self.list = ctk.CTkScrollableFrame(add, fg_color="transparent", scrollbar_button_color=LINE,
                                           scrollbar_button_hover_color=FAINT)
        self.list.pack(fill="both", expand=True, padx=(12, 8), pady=(8, 0))
        self.refresh_models()

    def clear_list(self, results):
        """Empties the list for search results, or for suggestions, which bring their own buttons."""
        for w in self.list.winfo_children():
            w.destroy()
        self.b_get.pack_forget()
        self.b_back.pack_forget()
        if results:
            self.b_get.pack(side="right")
            self.b_back.pack(side="right", padx=8)
        else:
            self.found = []
        self.get_buttons = []
        self.list._parent_canvas.yview_moveto(0)

    def show_suggestions(self):
        self.clear_list(False)
        names = self.engine.names()
        items = self.engine.suggestions(*self.memory())
        best = next((i for i, item in enumerate(items) if item[4] == "good"), None)
        for i, (title, about, repo, f, fit) in enumerate(items):
            row = ctk.CTkFrame(self.list, fg_color="transparent")
            row.pack(fill="x", pady=(0, 10))
            have = f["name"] in names
            blind = have and f["vision"] and not self.engine.sees(f["name"])
            b = button(row, "Get pictures" if blind else "Load" if have else "Download", lambda repo=repo, n=f["name"]: self.get_suggested(repo, n), height=30, width=100)
            b.pack(side="right", padx=(10, 6))
            text, color = ("On this PC", DIM) if have else FIT[fit]
            label(row, text, 12, color).pack(side="right")
            left = ctk.CTkFrame(row, fg_color="transparent")
            left.pack(side="left", padx=(6, 0))
            label(left, f"{title}   {core.total(f) / GB:.1f} GB", 13).pack(anchor="w")
            label(left, about, 12, DIM).pack(anchor="w", pady=(1, 0))
            self.get_buttons.append((b, i == best and not have))
        if not items:
            label(self.list, "No suggestions for this PC. Paste a link to a smaller model.", 12, FAINT).pack(anchor="w", padx=6)
        if self.states:  # not while the window is being built
            self.buttons()

    def code_page(self, page):
        top = card(page)
        top.pack(fill="x", pady=(0, 14))
        text = ctk.CTkFrame(top, fg_color="transparent")
        text.pack(side="left", padx=18, pady=16)
        label(text, "Code with your local model", 16, weight="bold").pack(anchor="w")
        label(text, "Choose a project folder. OpenCode opens in your browser and can read, edit and run code there. "
                    "It asks before each change and command.", 12, DIM, justify="left", wraplength=400).pack(anchor="w", pady=(4, 0))
        self.b_open = button(top, "Choose folder", self.choose_folder, True, width=130)
        self.b_open.pack(side="right", padx=18)
        other = card(page)
        other.pack(fill="x", pady=(0, 14))
        label(other, "Use the model in other apps", 13, weight="bold").pack(anchor="w", padx=18, pady=(14, 2))
        label(other, "For apps that accept an OpenAI-compatible server. If one asks for an API key, type anything.", 12, DIM,
              ).pack(anchor="w", padx=18, pady=(0, 8))
        self.connect = {}
        for name in ("Address", "Model name"):
            row = ctk.CTkFrame(other, fg_color="transparent")
            row.pack(fill="x", padx=18, pady=(0, 6 if name == "Address" else 14))
            label(row, name, 12, DIM, width=84, anchor="w").pack(side="left")
            b = button(row, "Copy", lambda n=name: self.copy_connect(n), height=28, width=64)
            b.pack(side="right")
            value = label(row, "", 12, anchor="w")
            value.pack(side="left", fill="x", expand=True)
            self.connect[name] = value, b
        label(page, "Recent folders", 13, DIM, "bold").pack(anchor="w", pady=(0, 8))
        self.recent = ctk.CTkFrame(page, fg_color="transparent")
        self.recent.pack(fill="x")
        label(page, "Allow always stops it from asking about similar actions, so use it with care. A project can hold its own "
                    "OpenCode settings that change these rules, so only open projects you trust. Small local models make "
                    "mistakes: read the changes before you keep them.", 12, FAINT, justify="left", wraplength=650,
              ).pack(anchor="w", pady=(14, 0))
        self.show_recent()

    def show_recent(self):
        for row in self.recent.winfo_children():
            row.destroy()
        folders = self.s["code_folders"][:3]
        if not folders:
            label(self.recent, "Folders you open show up here.", 12, FAINT).pack(anchor="w")
        for f in folders:
            path = Path(f)
            ctk.CTkButton(self.recent, text=f"{path.name}    {path.parent}", anchor="w", height=38, corner_radius=8, font=font(12),
                          fg_color=CARD, hover_color=LINE, text_color=TEXT, text_color_disabled=FAINT, border_width=1,
                          border_color=LINE, command=lambda f=f: self.open_code(f)).pack(fill="x", pady=(0, 6))

    def copy(self, text, what):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status.configure(text=what)

    def copy_connect(self, name):
        self.copy(self.connect[name][0].cget("text"), f"Copied the {name.lower()}.")

    def menu(self, parent, values, **kw):
        return ctk.CTkOptionMenu(parent, values=values, height=34, corner_radius=8, fg_color=FIELD, button_color=FIELD,
                                 button_hover_color=LINE, dropdown_fg_color=FIELD, dropdown_hover_color=LINE, text_color=TEXT,
                                 font=font(12), dropdown_font=font(12), dynamic_resizing=False, anchor="w", **kw)

    def log_box(self, parent, family=MONO):
        box = ctk.CTkTextbox(parent, fg_color=CARD, text_color="#cfd5e1", corner_radius=12, border_width=1, border_color=LINE,
                             font=font(12, family=family), wrap="word", state="disabled", scrollbar_button_color=LINE,
                             scrollbar_button_hover_color=FAINT)
        box.tag_config("bad", foreground=RED)
        box.tag_config("warn", foreground=AMBER)
        return box

    def logs_page(self, page):
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x", pady=(0, 10))
        names = [s.name for s in self.everything]
        pick = ctk.CTkSegmentedButton(row, values=names, command=self.show_log, font=font(12), fg_color=CARD, height=32,
                                      selected_color=FIELD, selected_hover_color=FIELD, unselected_color=CARD,
                                      unselected_hover_color=LINE, text_color=TEXT, corner_radius=8)
        pick.pack(side="left")
        button(row, "Copy", self.copy_log, height=32, width=70).pack(side="right")
        for svc in self.everything:
            svc.box, svc.tail = self.log_box(page), core.LogTail(svc.log)
        pick.set(names[0])
        self.show_log(names[0])

    def show_log(self, name):
        for svc in self.everything:
            svc.box.pack_forget()
            if svc.name == name:
                svc.box.pack(fill="both", expand=True)
                svc.box.see("end")
                self.log_shown = svc

    def copy_log(self):
        self.copy(core.hide_private(self.log_shown.box.get("1.0", "end-1c")),
                  f"Copied the {self.log_shown.name} log without your user name, emails and keys. Check it before you post it.")

    def updates_page(self, page):
        top = card(page)
        top.pack(fill="x", pady=(0, 14))
        text = ctk.CTkFrame(top, fg_color="transparent")
        text.pack(side="left", padx=18, pady=16)
        label(text, f"Local AI v{VERSION}", 16, weight="bold").pack(anchor="w")
        self.app_sub = label(text, "Not checked yet.", 12, DIM)
        self.app_sub.pack(anchor="w", pady=(4, 0))
        self.b_app = button(top, "Update", self.update_app, True)
        self.b_app.pack(side="right", padx=(0, 18))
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
        label(page, "Basalt release notes", 13, DIM, "bold").pack(anchor="w", pady=(0, 8))
        self.notes = self.log_box(page, SANS)
        self.notes.pack(fill="both", expand=True)

    def settings_page(self, page):
        def row(title, about):
            box = card(page)
            box.pack(fill="x", pady=(0, 14))
            text = ctk.CTkFrame(box, fg_color="transparent")
            text.pack(side="left", padx=18, pady=16)
            label(text, title, 14, weight="bold").pack(anchor="w")
            label(text, about, 12, DIM, justify="left", wraplength=400).pack(anchor="w", pady=(4, 0))
            return box
        if WIN:
            built = getattr(sys, "frozen", False)
            box = row("Start with Windows", "Opens this app beside the clock when you sign in. It does not load a model, so it uses "
                      "little memory." if built else "Works in the built app, not when it runs from source.")
            self.startup = ctk.CTkSwitch(box, text="", width=44, fg_color=FIELD, progress_color=BLUE, button_color=TEXT,
                                         button_hover_color=TEXT, command=self.set_startup, state="normal" if built else "disabled")
            self.startup.pack(side="right", padx=(0, 18))
            if core.starts_with_windows():
                self.startup.select()
        box = row("Chat backup", "Saves your chats, login, settings and uploaded files to one file. Keep it private: anyone who has it "
                                 "can read them. Models are not in it.")
        self.b_restore = button(box, "Restore", self.restore_chats)
        self.b_restore.pack(side="right", padx=(0, 18))
        self.b_backup = button(box, "Back up", self.back_up_chats, True)
        self.b_backup.pack(side="right", padx=8)

    def set_startup(self):
        on = bool(self.startup.get())
        try:
            core.start_with_windows(on, sys.executable)
            self.status.configure(text="Opens beside the clock when you sign in." if on else "No longer starts with Windows.")
        except Problem as e:
            (self.startup.deselect if on else self.startup.select)()
            messagebox.showerror(TITLE, str(e), parent=self)

    def with_chat_off(self, job):
        """Runs job while Open WebUI is off, and starts it again if it was on."""
        on = self.webui.state()[0] != "off"
        if on:
            self.say("Stopping Open WebUI for a moment...")
            self.webui.stop()
        try:
            return job()
        finally:
            if on:
                core.start_all([self.webui], threading.Event(), self.say)

    def back_up_chats(self):
        if self.states.get(self.webui.name, ("off",))[0] != "off" and not messagebox.askokcancel(
                TITLE, "Open WebUI closes for about a minute while this runs. A reply that is being written stops. Continue?", parent=self):
            return
        dest = filedialog.asksaveasfilename(parent=self, title="Save the chat backup", defaultextension=".zip",
                                            filetypes=[("Zip file", "*.zip")],
                                            initialfile=f"Local AI chats {time.strftime('%Y-%m-%d')}.zip")
        if dest:
            self.work("Backup", lambda: self.with_chat_off(lambda: self.backup.save(dest, self.cancel, self.progress)),
                      lambda _: self.status.configure(text=f"Saved {Path(dest).name}."), True)

    def restore_chats(self):
        source = filedialog.askopenfilename(parent=self, title="Choose a chat backup", filetypes=[("Zip file", "*.zip")])
        if source and messagebox.askyesno(
                TITLE, f"Replace the chats, login and settings on this PC with the ones in {Path(source).name}?\n\nOnly use a backup that "
                       "you made. What is here now is kept in a folder beside it, and you may have to sign in again.",
                default="no", icon="warning", parent=self):
            self.work("Restore", lambda: self.with_chat_off(lambda: self.backup.restore(source, self.cancel)),
                      lambda old: self.status.configure(text="Restored." + (f" Your old chats are in {old.name}." if old else "")), True)

    def switch_engine(self, name):
        key = next(e.key for e in core.ENGINES if e.name == name)
        if key == self.engine.key:
            return
        running = self.running()
        if self.busy or running and not messagebox.askyesno(
                TITLE, f"Switch to {name}? This stops what is running now.", parent=self):
            self.engine_pick.set(self.engine.name)
            return

        def job():
            for svc in reversed(self.everything if running else ()):
                svc.stop()

        def done(_):
            self.s.data["engine"] = key
            self.s.save()
            self.load()
            self.show("Models")
            self.status.configure(text=f"Using {name}.")
            self.check_update(True)
        self.work("Switch", job, done)

    def running(self):
        """Whether anything that this app started is on. The user's own Ollama or Strata does not count."""
        mine = [s.name for s in self.everything if not s.external]
        return any(self.states.get(n, ("off",))[0] != "off" for n in mine)

    # ------------------------------------------------------------ background work

    def watch(self):
        while not self.closing:
            try:
                services, engine = self.everything, self.engine
                states = {s.name: s.state() for s in services}
                u = core.usage()
                u["low"] = ""
                if engine.key == "basalt" and states[engine.name][0] == "ready":
                    u["reserve"] = engine.setting("ram-reserve-mib", 2048)
                    u["low"] = core.low_memory(u["ram_total"] - u["ram_used"], u["reserve"])
                    if u["low"]:
                        u["top"] = core.biggest_programs()
                self.events.put(lambda s=services, st=states, u=u: s is self.everything and self.draw(st, u))
            except Exception as e:
                self.say(f"Could not read usage: {e}")
            self.wake.wait(1.5 if self.running() else 3)
            self.wake.clear()

    def pump(self):
        try:
            while True:
                self.events.get_nowait()()
        except queue.Empty:
            pass
        finally:  # also after an error, or the window would freeze. Not earlier: slow updates would never let it rest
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
            self.events.put(self.wake.set)  # shows the new state now, not at the next look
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
        if not self.measured:  # the suggestions depend on how much memory there is
            self.measured = True
            if not self.found:
                self.show_suggestions()
        if self.engine.service.external and self.engine.names() != self.listed:
            self.listed = self.engine.names()
            self.refresh_models()
        on = [name for name, (state, _) in states.items() if state != "off"]
        self.tray.set_tip(f"{TITLE}: {', '.join(on)} running" if on else f"{TITLE}: nothing is running")
        self.buttons()

    def warn_memory(self, u):
        if self.states[self.engine.name][0] != "ready":
            self.usual = None
        if not u["low"] and self.usual:
            text = (f"Replies are much slower than usual: {self.speed:.0f} instead of {self.usual:.0f} tokens/s. Part of the model may "
                    "have been moved out of the graphics card. Close games and other programs that use the card, then press Stop and Start.")
            self.show_warning(text, AMBER)
            return
        if not u["low"]:
            self.warning.pack_forget()
            return
        free, limit = (u["ram_total"] - u["ram_used"]) / GB, u["reserve"] / 1024
        top = ", ".join(f"{name} {size / GB:.1f} GB" for name, size in u["top"])
        start = f"Out of memory: {free:.1f} GB free. Basalt refuses messages" if u["low"] == "full" else \
            f"Memory is low: {free:.1f} GB free. Basalt refuses messages"
        self.show_warning(f"{start} below {limit:.0f} GB. Close something you don't need. Using the most: {top}.",
                          RED if u["low"] == "full" else AMBER)

    def show_warning(self, text, color):
        self.warning_text.configure(text=text, text_color=color)
        if not self.warning.winfo_manager():
            self.warning.pack(fill="x", pady=(0, 14), before=self.grid_box)

    def mode(self):
        """What the main button does now: setup, model, start or stop."""
        if not all(s.installed() for s in self.services):
            return "setup"
        if self.running():
            return "stop"  # also while only one of them runs
        return "start" if self.engine.current() else "model"

    def buttons(self):
        mode = self.mode()
        ready = self.states and all(self.states[s.name][0] == "ready" for s in self.services)
        engine, outside = self.engine, self.engine.service.external
        what = "Open WebUI" if outside else f"{engine.name} and Open WebUI"
        title, sub, action = {
            "setup": ("Welcome", f"Set up installs {what} in this folder. It needs about 8 GB of space. To use another engine, "
                                 "choose it on the Models page first.", "Set up"),
            "model": (f"Open {engine.name}", f"Open {engine.name}{engine.hint} to use it here.", "Models") if outside else
                     ("Add a model", "Everything is installed. Next, download a model to run.", "Add model"),
            "start": ("Ready to start", engine.current() or "", "Start"),
            "stop": ("Running" if ready else "Partly running", engine.current() or "", "Stop"),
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
            primary = b in (self.b_load, self.b_get, self.b_update, self.b_open, self.b_app, self.b_backup) or b is self.b_main and not stop
            b.configure(state="normal" if ok else "disabled", fg_color=BLUE if primary and ok else FIELD)
        on(self.b_main, not self.busy or self.busy == "Start" and stop)
        on(self.b_chat, self.states.get(self.webui.name, ("off",))[0] == "ready")
        on(self.b_find, not self.busy and mode != "setup")
        on(self.b_load, not self.busy and mode != "setup" and engine.names())
        on(self.b_check, not self.busy)
        on(self.b_delete, not self.busy and self.engine.files())
        self.engine_pick.configure(state="disabled" if self.busy else "normal")
        on(self.b_open, not self.busy and self.engine.current())
        for b in self.recent.winfo_children():
            if isinstance(b, ctk.CTkButton):
                b.configure(state="normal" if not self.busy and self.engine.current() else "disabled")
        on(self.b_app, not self.busy and self.new_app)
        on(self.b_context, not self.busy and self.engine.current())
        on(self.b_get, not self.busy and self.found)
        for b, best in self.get_buttons:
            ok = not self.busy and mode != "setup"
            b.configure(state="normal" if ok else "disabled", fg_color=BLUE if best and ok else FIELD,
                        hover_color=BLUE_HOVER if best else LINE)
        model = engine.api_name()
        for name, text in (("Address", engine.url), ("Model name", model or "No model yet")):
            value, b = self.connect[name]
            value.configure(text=text)
            on(b, name == "Address" or model)
        on(self.b_update, not self.busy and self.release)
        for b in (self.b_backup, self.b_restore):
            on(b, not self.busy and self.webui.installed())

    def tail(self):
        for svc in self.everything:
            fresh, lines = svc.tail.read()
            box = svc.box
            if not (fresh or lines):
                continue
            follow = box.yview()[1] > 0.99
            box.configure(state="normal")
            if fresh:
                box.delete("1.0", "end")
            for line in lines:
                hit = re.search(r"\btg=\d+\s+([\d.]+)t/s|(?<!prompt )\beval time =.*?/\s*(\d+) tokens.*?([\d.]+) tokens per second", line)
                if hit and svc is self.services[0]:
                    self.speed = float(hit[1] or hit[3])
                    if hit[2] and not fresh:  # a fresh log is from before
                        self.usual = self.engine.note_speed(int(hit[2]), self.speed)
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
        parts = {"basalt": "Basalt, NVIDIA cuBLAS and ", "llamacpp": "llama.cpp and "}.get(self.engine.key, "")
        if messagebox.askokcancel(TITLE, f"This downloads {parts}Open WebUI from their official sites into\n"
                                         f"{self.installer.web.parent}\n\nEach has its own license. Continue?", parent=self):
            self.work("Setup", lambda: self.installer.install(self.cancel, self.progress, self.say),
                      lambda _: (self.status.configure(text="Setup is done. Choose a model next."), self.show("Models"),
                                 self.check_update(True)), True)

    def start_all(self):
        def ready(_):
            self.status.configure(text="Running.")
            if self.s["open_browser"]:
                self.open_chat()
        self.work("Start", lambda: self.bring_up(self.services), ready)

    def bring_up(self, services):
        """Runs off the UI thread. Also gets an engine's newer version when this app's update calls for one."""
        if self.engine.service in services and self.engine.service.state()[0] == "off":
            self.engine.prepare(self.cancel, self.progress, self.say)
        core.start_all(services, self.cancel, self.say)

    def stop_all(self, then=None):
        if self.busy == "Start":
            self.cancel.set()
            self.after(200, lambda: self.stop_all(then))
            return

        def job():
            self.say("Stopping...")
            for svc in reversed(self.everything):
                svc.stop()
        self.work("Stop", job, lambda _: (self.status.configure(text="Stopped."), then and then()))

    def open_chat(self):
        core.open_page(f"http://127.0.0.1:{self.webui.port}")

    # Coding

    def choose_folder(self):
        last = next(iter(self.s["code_folders"]), None)
        folder = filedialog.askdirectory(parent=self, title="Choose a project folder", mustexist=True,
                                         initialdir=Path(last).parent if last else None)
        if folder:
            self.open_code(folder)

    def open_code(self, folder):
        try:
            folder = self.coder.check_folder(folder)
        except Problem as e:
            messagebox.showerror(TITLE, str(e), parent=self)
            return
        if not self.coder.current() and not messagebox.askokcancel(
                TITLE, f"This downloads OpenCode {self.coder.VERSION} (130 MB) from its official GitHub page into\n{self.coder.root}\n\n"
                       "It is open source under the MIT license. Continue?", parent=self):
            return

        def job():
            if not self.coder.current():
                self.coder.install(self.cancel, self.progress, self.say)
            self.bring_up([self.engine.service])
            self.say("Loading the model...")
            self.coder.configure()
            core.start_all([self.coder.service], self.cancel, self.say)
            self.coder.remember(folder)
            return self.coder.link(folder)

        def done(link):
            self.show_recent()
            self.status.configure(text=f"Opened {folder.name} in your browser.")
            if (self.engine.context() or 65536) < 65536:
                self.status.configure(text=f"Opened {folder.name}. A context size of 64K or more works better for code.")
            core.open_page(link)
        self.work("Code", job, done, True)

    def refresh_models(self):
        names, now = self.engine.names(), self.engine.current()
        self.pick.configure(values=names or ["No models yet"])
        self.pick.set(now if now in names else names[0] if names else "No models yet")
        self.context.set(f"{(self.engine.context() or 32768) // 1024}K")
        if not self.found:
            self.show_suggestions()

    def set_context(self):
        tokens = int(self.context.get().removesuffix("K")) * 1024

        def job():
            self.engine.set_context(tokens)
            if self.coder.current():
                self.coder.configure()
            if self.engine.service.state()[0] == "off":
                return f"Context size is {tokens // 1024}K from the next start."
            self.say(f"Restarting {self.engine.name} with the new context size...")
            self.engine.service.stop()
            self.bring_up([self.engine.service])
            return f"Context size is now {tokens // 1024}K."
        self.work("Context size", job, lambda text: (self.refresh_models(), self.status.configure(text=text)), True)

    def load_model(self, name=None):
        name = name or self.pick.get()
        if name not in self.engine.names():
            return

        def job():
            engine = self.engine
            if engine.service.external:
                engine.service.stop()  # frees the memory of the model before
            if name != engine.current():
                engine.select(name)
                if self.coder.current() and not engine.service.external:
                    self.coder.configure()
            self.say(f"Starting {engine.name} with this model...")
            if not engine.service.external:
                engine.service.stop()
            self.bring_up(self.services)
        self.work("Load model", job, lambda _: (self.refresh_models(), self.status.configure(text=f"Loaded {name}.")), True)

    def delete_model(self):
        name = self.pick.get()
        if name not in self.engine.names():
            return
        if messagebox.askyesno(TITLE, f"Delete {name}?\n\nThis frees {self.engine.size(name) / GB:.1f} GB. It cannot be undone: to "
                                      "use the model again you would have to download it again.", default="no", icon="warning", parent=self):
            self.work("Delete", lambda: self.engine.delete(name, self.engine.service.state()[0] != "off"),
                      lambda _: (self.refresh_models(), self.status.configure(text=f"Deleted {name}.")))

    def find_files(self):
        link = self.link.get()

        def show(files):
            self.clear_list(True)
            self.found = files
            self.choice.set(self.engine.best(files, *self.memory()))
            for i, f in enumerate(files):
                row = ctk.CTkFrame(self.list, fg_color="transparent")
                row.pack(fill="x", pady=5)
                text, color = FIT[self.engine.fit(f, *self.memory())]
                label(row, text, 12, color).pack(side="right", padx=(10, 6))
                ctk.CTkRadioButton(row, text=f"{f['name']}   {core.total(f) / GB:.1f} GB", value=i, variable=self.choice,
                                   font=font(12), text_color=TEXT, fg_color=BLUE, hover_color=BLUE_HOVER, border_color=FAINT,
                                   radiobutton_width=18, radiobutton_height=18).pack(side="left")
            self.update_idletasks()
            self.list._parent_canvas.yview_moveto(max(self.choice.get() - 1, 0) / len(files))  # shows the chosen one
            self.status.configure(text=f"Found {len(files)} file{'s' * (len(files) != 1)}. Pick one to download.")
            self.buttons()
        self.work("Search", lambda: core.list_hf_files(link, self.engine.ext), show)

    def memory(self):
        """Bytes of graphics memory (known for NVIDIA cards) and RAM."""
        vram = (self.stats.get("vram_total") or 0) * 1024 ** 2
        if self.engine.key != "basalt":  # Basalt runs only on NVIDIA
            vram = max(vram, self.stats.get("card", 0))
        return vram, self.stats.get("ram_total", 0)

    def get_suggested(self, repo, name):
        def job():
            f = next((f for f in core.list_hf_files(repo, self.engine.ext) if f["name"] == name), None)
            if not f:
                raise Problem("This model is no longer on Hugging Face under that name. Paste a link to another one.")
            return f
        if name in self.engine.names() and self.engine.sees(name):
            self.load_model(name)
        else:
            self.work("Search", job, self.get_model)

    def get_model(self, f=None):
        f = f or self.found[self.choice.get()]
        warning = self.engine.warning(f, *self.memory())
        if warning and not messagebox.askyesno(TITLE, warning + "\n\nDownload it anyway?", default="no", parent=self):
            return
        want = [(p, self.engine.dir / p["name"]) for p in f["parts"]]
        if f.get("vision"):
            want.insert(0, (f["vision"], self.engine.vision(f["name"])))  # first, so a model that is here can use it
        if f["name"] in self.engine.names() and all(dest.exists() for _, dest in want):
            return self.load_model(f["name"])

        def job():
            for p, dest in want:
                if not dest.exists():
                    core.download(p["url"], dest, p["size"], p["sha256"], self.cancel, self.progress)
        self.work("Download", job,
                  lambda _: (self.refresh_models(), self.load_model(f["name"])), True)

    def check_update(self, quiet=False):
        if self.busy:
            return

        def show(r):
            self.new_app, basalt, problem = r
            if self.self_update.exe:
                self.app_sub.configure(text=f"{self.new_app['tag']} is available." if self.new_app else "You have the newest version.",
                                       text_color=AMBER if self.new_app else DIM)
            else:
                self.app_sub.configure(text="Running from source, so it does not update itself.")
                self.new_app = None
            if basalt:
                show_basalt(*basalt)
            else:
                self.version_sub.configure(text="Could not check." if problem else "Not installed.")
            if self.new_app:
                self.nav["Updates"].configure(text="Updates  \u25cf")
                self.status.configure(text=f"Local AI {self.new_app['tag']} is available.")
            self.buttons()
            if problem and not quiet:
                messagebox.showerror(TITLE, problem, parent=self)

        def show_basalt(have, rel):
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
            if newer or not quiet:
                self.status.configure(text=f"Basalt {rel['tag']} is available." if newer else "Basalt is up to date.")

        def job():
            new = basalt = problem = None
            try:
                new = self.self_update.latest()
                if self.basalt.service.installed():
                    basalt = self.updater.installed(), self.updater.latest()
            except Problem as e:
                problem = str(e)
            return new, basalt, problem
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

    def update_app(self):
        rel = self.new_app
        if not messagebox.askyesno(TITLE, f"Update Local AI to {rel['tag']}?\n\nThe window closes and opens again. Anything that is "
                                          "running keeps running.", parent=self):
            return
        self.work("App update", lambda: self.self_update.install(rel, self.cancel, self.progress, self.say),
                  lambda _: (self.self_update.restart(), self.quit_now()), True)

    def update_basalt(self):
        rel = self.release
        if not messagebox.askyesno(TITLE, f"Update Basalt to {rel['tag']}?\n\nBasalt will stop during the update. Your models and "
                                          "settings stay, and the old version comes back if the new one fails.", parent=self):
            return
        running = self.states.get(self.basalt.name, ("off",))[0] != "off"

        def job():
            self.updater.install(rel, self.cancel, self.progress, self.say)
            if running:
                core.start_all([self.basalt.service], self.cancel, self.say)
        self.work("Update", job, lambda _: (self.status.configure(text=f"Updated to {rel['tag']}."), self.check_update(True)))

    # ------------------------------------------------------------ window and tray

    def reveal(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def tray_menu(self, later):
        """Runs on the tray's thread, so it only reads."""
        free, running = not self.busy, self.running()
        chat = self.states.get(self.webui.name, ("off",))[0] == "ready"
        return [("Open Local AI", later(self.reveal), True), ("Open chat", later(self.open_chat), chat),
                ("Code...", later(lambda: (self.reveal(), self.show("Code"))), True), None,
                ("Stop everything", later(self.stop_all), free) if running else
                ("Start", later(lambda: (self.reveal(), self.main_action())), free), None,
                ("Quit", later(lambda: (self.reveal(), self.close(True))), True)]

    def close(self, leave=False):
        """The window's X keeps running programs reachable from the tray; Quit in the tray (leave) ends the app."""
        if self.busy in ("Update", "Stop", "Backup", "Restore"):
            messagebox.showinfo(TITLE, f"{self.busy} is still running. Close the window when it is done.", parent=self)
            return
        if self.busy in ("Setup", "Download") and not messagebox.askyesno(
                TITLE, f"{self.busy} is still running. Stop it and close? It continues where it left off next time.", parent=self):
            return
        if self.running():
            answer = messagebox.askyesnocancel(TITLE, "Stop everything that is running?\n\nYes: stop it and free the memory.\nNo: "
                                               + ("keep it running, with this app beside the clock." if self.tray.shown and not leave
                                                  else "quit this app and leave it running."), parent=self)
            if answer is None:
                return
            if answer:
                self.cancel.set()
                return self.stop_when_free()
            if not leave and self.tray.shown:
                return self.withdraw()
        self.quit_now()

    def stop_when_free(self):
        if self.busy:
            self.after(200, self.stop_when_free)
        else:
            self.stop_all(self.quit_now)

    def quit_now(self):
        self.closing = True
        self.cancel.set()
        self.tray.remove()
        self.destroy()


def main():
    if "--check" in sys.argv:
        tk.Tcl()
        return  # an update runs this to see that the new file starts
    if "--stop" in sys.argv:
        s = core.Settings()
        for svc in (core.Coder(s, core.Models(s)).service, *reversed(core.make_services(s))):
            svc.stop()
        return
    if not tray.only_copy(20 if "--updated" in sys.argv else 0):  # after an update, the old copy gets time to close
        if "--tray" not in sys.argv:
            tray.show_running_app()
        return
    if not WIN and getattr(sys, "frozen", False):
        core.add_menu_entry(Path(sys.executable), asset("logo.png"))
    try:
        if WIN and getattr(sys, "frozen", False) and core.starts_with_windows():
            core.start_with_windows(True, sys.executable)  # the app may have moved since
        App(autostart="--start" in sys.argv, hidden="--tray" in sys.argv).mainloop()
    except Problem as e:
        messagebox.showerror(TITLE, str(e))


if __name__ == "__main__":
    main()
