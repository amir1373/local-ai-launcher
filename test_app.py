"""Opens the real window without starting anything. Skipped where there is no screen."""
import sys
import time
import tkinter
import traceback

import pytest

import core

import app


@pytest.fixture(scope="module")
def window(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("app")
    app.App.check_update = lambda *a, **k: None
    s = core.Settings(tmp_path / "settings.json")
    for key in ("basalt_app", "llamacpp", "openwebui", "opencode"):
        s.data[key] = str(tmp_path / key)
    s.data["engine"] = "llamacpp"
    try:
        w = app.App(s)
    except tkinter.TclError as e:
        if "display" not in str(e):
            raise
        pytest.skip(f"no screen: {e}")
    w.errors = []  # Tk drops what a callback raises, so until() checks this
    for name in ("showerror", "askyesno", "askokcancel", "askyesnocancel"):  # a real one would wait for a click forever
        setattr(app.messagebox, name, lambda title, text, name=name, **k: w.errors.append(f"{name}: {text}"))
    w.report_callback_exception = lambda kind, e, trace: w.errors.append("".join(traceback.format_exception(e)))
    yield w
    w.quit_now()


def until(w, ok):
    """Runs the window until ok() is true, for at most 20 seconds.

    It has to be the main loop: background threads that clean up fonts wait for it."""
    end = time.time() + 20

    def look():
        if ok() or w.errors or time.time() > end:
            w.quit()
        else:
            w.after(20, look)
    w.after(0, look)
    w.mainloop()
    assert not w.errors, w.errors.pop()
    if not ok():
        stuck = "".join("\n" + "".join(traceback.format_stack(f)[-8:]) for f in sys._current_frames().values())
        raise AssertionError(f"waited too long. busy: {w.busy}, engine: {w.engine.key}, states: {w.states}{stuck}")


def test_every_page_and_engine(window):
    w = window
    for e in core.ENGINES:
        w.switch_engine(e.name)
        until(w, lambda: w.engine.key == e.key and w.states)
        for page in w.pages:
            w.show(page)
            w.update()
        w.show("Home")
        assert w.hero.cget("text") == "Welcome" and w.b_main.cget("text") == "Set up"
    assert core.Settings(w.s.path)["engine"] == "strata"


def test_a_switch_leaves_no_timers_behind(window):
    w = window
    w.load()
    w.load()
    assert not w.dead_timers()
    box = app.ctk.CTkTextbox(w)
    box.destroy()
    assert w.dead_timers()  # what load() has to clear
    w.load()
    assert not w.dead_timers()


def test_ready_to_start_once_installed(window):
    w = window
    w.switch_engine("llama.cpp")
    until(w, lambda: w.engine.key == "llamacpp")
    for exe in (w.engine.exe, core.python_program(core.Path(w.s["openwebui"]) / "venv", "open-webui")):
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
    w.buttons()
    assert w.hero.cget("text") == "Add a model"
    w.engine.dir.mkdir(parents=True)
    (w.engine.dir / "a.gguf").write_bytes(b"x")
    w.engine.select("a.gguf")
    w.buttons()
    w.refresh_models()
    assert w.connect["Address"][0].cget("text") == "http://127.0.0.1:8080/v1" and w.connect["Model name"][0].cget("text") == "a"
    w.copy_connect("Model name")
    assert w.clipboard_get() == "a"
    assert w.hero.cget("text") == "Ready to start" and w.pick.get() == "a.gguf" and w.b_load.cget("state") == "normal"


def test_suggestions_and_search_results(window, monkeypatch):
    w, asked = window, []
    pc = {**core.usage(), "low": "", "vram_total": 8192, "gpu": 0, "vram_used": 0, "temp": 0, "ram_total": 32 * core.GB}
    monkeypatch.setattr(core, "usage", lambda: dict(pc))
    w.wake.set()
    until(w, lambda: w.stats.get("ram_total") == pc["ram_total"] and w.stats.get("vram_total") == 8192)  # a real look may be on its way
    w.show_suggestions()
    assert len(w.get_buttons) == 4 and [best for _, best in w.get_buttons] == [True, False, False, False]
    assert w.get_buttons[0][0].cget("state") == "normal" and not w.b_get.winfo_manager()
    files = [{"name": n, "size": size * core.GB, "parts": []} for n, size in (("small-Q4_K_M.gguf", 3), ("huge-Q8_0.gguf", 90))]
    monkeypatch.setattr(core, "list_hf_files", lambda link, ext: files)
    w.link.insert(0, "a/b")
    w.find_files()
    until(w, lambda: not w.busy)
    assert w.found == files and w.b_get.winfo_manager() and w.choice.get() == 0 and not w.get_buttons
    w.show_suggestions()
    assert not w.found and len(w.get_buttons) == 4 and not w.b_get.winfo_manager()
    name = core.SUGGESTED["llamacpp"][3][3][0][0]
    monkeypatch.setattr(core, "list_hf_files", lambda link, ext: [{"name": name, "size": 1, "parts": []}])
    monkeypatch.setattr(w, "get_model", asked.append)
    w.get_buttons[3][0].invoke()
    until(w, lambda: not w.busy)
    assert asked[0]["name"] == name


def test_an_error_does_not_freeze_the_window(window):
    w, ran = window, []
    w.events.put(lambda: 1 / 0)
    w.events.put(lambda: ran.append(1))
    with pytest.raises(AssertionError, match="ZeroDivisionError"):
        until(w, lambda: False)
    until(w, lambda: ran)


def test_memory_of_other_cards(window, monkeypatch):
    w = window
    monkeypatch.setattr(w, "stats", {"card": 16 * core.GB, "ram_total": 32 * core.GB})
    assert w.engine.key == "llamacpp" and w.memory() == (16 * core.GB, 32 * core.GB)
    monkeypatch.setattr(w, "engine", w.basalt)
    assert w.memory()[0] == 0


def test_settings_page(window, tmp_path, monkeypatch):
    w = window
    w.show("Settings")
    until(w, lambda: not w.busy)
    w.buttons()
    assert w.b_backup.cget("state") == "normal" and w.b_restore.cget("state") == "normal"
    if app.WIN:
        assert not w.startup.get() and w.startup.cget("state") == "disabled"  # from source
    seen = []
    monkeypatch.setattr(w.backup, "save", lambda dest, *a: seen.append(dest))
    monkeypatch.setattr(app.filedialog, "asksaveasfilename", lambda **k: str(tmp_path / "x.zip"))
    w.back_up_chats()
    until(w, lambda: not w.busy)
    assert seen == [str(tmp_path / "x.zip")] and w.status.cget("text") == "Saved x.zip."


def test_picture_file_comes_with_the_model(window, monkeypatch):
    w, got = window, []
    part = {"name": "eyes.gguf", "url": "u1", "size": 1, "sha256": "x"}
    model = {"name": "see.gguf", "url": "u2", "size": 1, "sha256": "x"}
    monkeypatch.setattr(core, "download", lambda url, dest, *a: (got.append(dest.name), dest.write_bytes(b"x")))
    monkeypatch.setattr(w, "load_model", lambda name=None: got.append("load " + name))
    w.get_model({**model, "parts": [model], "vision": part})
    until(w, lambda: not w.busy and len(got) == 3)
    assert got == ["see.gguf.mmproj", "see.gguf", "load see.gguf"] and w.engine.sees("see.gguf")


def test_slow_replies_are_noticed(window, monkeypatch):
    w = window
    w.engine.select("a.gguf")
    line = "0.1 I slot print_timing: id  0 | task 0 |        eval time =   13221.68 ms /   120 tokens (  111.11 ms per token, {:8.2f} tokens per second)"
    prompt = "0.1 I slot print_timing: id  0 | task 0 | prompt eval time =     570.08 ms /    18 tokens (   31.67 ms per token,     1.00 tokens per second)"
    name, pc = w.engine.name, {**core.usage(), "low": ""}
    monkeypatch.setattr(core.Service, "state", lambda self: ("ready" if self.name == name else "off", None))

    def replies(*speeds):
        lines = [x for s in speeds for x in (prompt, line.format(s))]
        monkeypatch.setattr(w.services[0].tail, "read", lambda: (False, [lines.pop(0)] if lines else []))
        until(w, lambda: not lines)
        w.draw({s.name: s.state() for s in w.everything}, pc)
    replies(44, 43)
    assert w.speed == 43 and not w.warning.winfo_manager()
    replies(6, 6)
    assert w.warning.winfo_manager() and "6 instead of 44" in w.warning_text.cget("text")
    replies(42)
    assert not w.warning.winfo_manager()
