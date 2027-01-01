"""Opens the real window without starting anything. Skipped where there is no screen."""
import tkinter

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
    w.report_callback_exception = lambda kind, e, trace: pytest.fail(f"{kind.__name__}: {e}")
    yield w
    w.quit_now()


def until(w, ok):
    """Runs the window until ok() is true, for at most 20 seconds."""
    stop = []
    timer = w.after(20000, lambda: stop.append(1))
    while not ok():
        assert not stop, "waited too long"
        w.update()
    w.after_cancel(timer)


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
    assert w.hero.cget("text") == "Ready to start" and w.pick.get() == "a.gguf" and w.b_load.cget("state") == "normal"
