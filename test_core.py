import hashlib
import http.server
import json
import sys
import threading
import zipfile
from pathlib import Path

import pytest

import core


def settings(tmp_path):
    s = core.Settings(tmp_path / "settings.json")
    s.data.update(basalt_app=str(tmp_path / "Basalt" / "app"), uv=str(tmp_path / "Basalt" / "uv" / "uv.exe"))
    return s


@pytest.mark.parametrize("link, want", [
    ("owner/model", ("owner/model", "main", None)),
    ("https://huggingface.co/owner/model", ("owner/model", "main", None)),
    ("huggingface.co/owner/model/tree/main", ("owner/model", "main", None)),
    ("https://huggingface.co/o/m/blob/main/a%20b.basalt?download=true", ("o/m", "main", "a b.basalt")),
    ("https://huggingface.co/o/m/resolve/v2/sub/x.basalt", ("o/m", "v2", "sub/x.basalt")),
])
def test_links(link, want):
    assert core.parse_hf_link(link) == want


@pytest.mark.parametrize("link", ["https://evil.example/o/m", "http://huggingface.co/o/m", "https://huggingface.co/datasets/o/m",
                                  "https://huggingface.co.evil.example/o/m", "https://huggingface.co/o/m/blob/main/x.gguf", ""])
def test_bad_links(link):
    with pytest.raises(core.Problem):
        core.parse_hf_link(link)


def test_version_order():
    assert core.version_key("v0.12.0") > core.version_key("v0.9.3")
    assert core.version_key("v0.12.0") == core.version_key("0.12.0 (abc)")


def test_fit_warning():
    vram, ram = 8 * core.GB, 32 * core.GB
    assert core.fit_warning("Qwen4-35B.basalt", 26 * core.GB, vram, ram) is None
    assert "graphics card" in core.fit_warning("Muse-Glimmer-30B.basalt", 12 * core.GB, vram, ram)


def test_best_file():
    files = [{"name": n, "size": s} for n, s in (("a-6GB-8GB-v4.basalt", 1), ("a-6GB-8GB.basalt", 2), ("a-8GB.basalt", 3),
                                                 ("a-16GB.basalt", 4))]
    assert core.best_file(files, 7.96) == 2
    assert core.best_file(files, 15.9) == 3
    assert core.best_file([{"name": "x.basalt", "size": 9}, {"name": "y.basalt", "size": 5}], 8) == 1


def test_start_works_while_the_log_is_open(tmp_path):
    log = tmp_path / "logs" / "a.log"
    log.parent.mkdir()
    svc = core.Service("Test", tmp_path, [sys.executable, "-c", "print('hello')"], 1, log)
    with open(log, "ab") as held:
        held.write(b"old\n")
        held.flush()
        assert svc.start().wait(20) == 0
    assert log.read_bytes().split() == [b"old", b"hello"]


def test_log_tail(tmp_path):
    f = tmp_path / "a.log"
    t = core.LogTail(f)
    assert t.read() == (False, [])
    f.write_bytes(b"one\r\n\x1b[31mtwo\x1b[0m\npar")
    assert t.read() == (False, ["one", "two"])
    with open(f, "ab") as h:
        h.write(b"tial\n")
    assert t.read() == (False, ["partial"])
    f.write_bytes(b"new\n")
    assert t.read() == (True, ["new"])


@pytest.fixture
def server():
    data = bytes(range(256)) * 20_000
    cut = {"left": 1}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            start = int(self.headers["Range"].split("=")[1].rstrip("-"))
            body = data[start:]
            self.send_response(206)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if cut["left"]:
                cut["left"] -= 1
                body = body[:1_500_000]
                self.close_connection = True
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}/f", data
    s.shutdown()


def test_download_resumes_and_verifies(tmp_path, server):
    url, data = server
    out = core.download(url, tmp_path / "m.basalt", len(data), hashlib.sha256(data).hexdigest(), threading.Event())
    assert out.read_bytes() == data and not (tmp_path / "m.basalt.part").exists()


def test_download_rejects_bad_checksum(tmp_path, server):
    url, data = server
    with pytest.raises(core.Problem, match="checksum"):
        core.download(url, tmp_path / "m.basalt", len(data), "0" * 64, threading.Event())
    assert list(tmp_path.glob("m.basalt*")) == []


def test_select_keeps_settings_and_restores_on_refusal(tmp_path, monkeypatch):
    s = settings(tmp_path)
    m = core.Models(s)
    m.dir.mkdir(parents=True)
    for n in ("Qwen4-A-STQ-2.basalt", "Qwen4-A-STQ-3.basalt", "Other.basalt"):
        (m.dir / n).write_bytes(b"x")
    first = {"model": "models/Qwen4-A-STQ-2.basalt", "alias": "qwen4", "max-context": 262144}
    core.write_json(m.config, {"version": 2, "models": [first], "server": {"port": 8080}})
    monkeypatch.setattr(core, "run", lambda *a, **k: (0, ""))
    m.select("Qwen4-A-STQ-3.basalt")
    assert m.read()["models"][0] == {**first, "model": "models/Qwen4-A-STQ-3.basalt"}
    m.select("Other.basalt")
    assert m.read()["models"][0]["max-context"] == 32768 and m.read()["server"] == {"port": 8080}
    m.select("Qwen4-A-STQ-2.basalt")
    assert m.read()["models"][0] == first
    monkeypatch.setattr(core, "run", lambda *a, **k: (1, "bad flag"))
    with pytest.raises(core.Problem, match="bad flag"):
        m.select("Other.basalt")
    assert m.current() == "Qwen4-A-STQ-2.basalt"


def test_context_size_is_kept_only_when_basalt_accepts_it(tmp_path, monkeypatch):
    m = core.Models(settings(tmp_path))
    m.dir.mkdir(parents=True)
    core.write_json(m.config, {"version": 2, "models": [{"model": "models/a.basalt", "alias": "a", "max-context": 32768}]})
    monkeypatch.setattr(core, "run", lambda *a, **k: (0, ""))
    m.set_context(65536)
    assert m.read()["models"][0] == {"model": "models/a.basalt", "alias": "a", "max-context": 65536}
    monkeypatch.setattr(core, "run", lambda *a, **k: (1, "too large"))
    with pytest.raises(core.Problem, match="too large"):
        m.set_context(262144)
    assert m.setting("max-context", 0) == 65536


def test_low_memory():
    assert [core.low_memory(int(gb * core.GB), 2048) for gb in (4, 2.5, 1.9)] == ["", "low", "full"]


def test_open_webui_only_accepts_its_own_page(tmp_path):
    _, web = core.make_services(settings(tmp_path))
    assert web.env["CORS_ALLOW_ORIGIN"] == "http://127.0.0.1:3000;http://localhost:3000"


class FakeService:
    stopped = False

    def stop(self):
        self.stopped = True


def fake_install(tmp_path, monkeypatch, fail):
    s = settings(tmp_path)
    app = Path(s["basalt_app"])
    (app / "bin").mkdir(parents=True)
    (app / "models").mkdir()
    (app / "bin" / "basalt.exe").write_text("old")
    (app / "bin" / "cublas64_13.dll").write_text("dll")
    (app / "models" / "m.basalt").write_text("model")
    (app / "basalt_config.json").write_text("{}")

    def fake_download(url, dest, *a):
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("basalt-v9/bin/basalt.exe", "new")
            z.writestr("basalt-v9/models/README.md", "readme")
        return dest

    def fake_run(cmd, **k):
        if "sync" in cmd:
            return 0, ""
        if "--version" in cmd:
            return 0, "v9.0.0"
        return (1, "doctor says no") if fail and "doctor" in cmd else (0, "")
    monkeypatch.setattr(core, "download", fake_download)
    monkeypatch.setattr(core, "run", fake_run)
    u = core.Updater(s, FakeService())
    rel = {"tag": "v9.0.0", "url": "", "size": 1, "sha256": ""}
    return u, app, lambda: u.install(rel, threading.Event())


def test_update_keeps_models_and_settings(tmp_path, monkeypatch):
    u, app, go = fake_install(tmp_path, monkeypatch, fail=False)
    go()
    assert u.service.stopped
    assert (app / "bin" / "basalt.exe").read_text() == "new"
    assert (app / "bin" / "cublas64_13.dll").exists()
    assert (app / "models" / "m.basalt").read_text() == "model" and (app / "basalt_config.json").exists()
    assert (app.parent / "app-previous" / "bin" / "basalt.exe").read_text() == "old"
    assert not (app.parent / "update").exists()


def test_failed_update_rolls_back(tmp_path, monkeypatch):
    u, app, go = fake_install(tmp_path, monkeypatch, fail=True)
    with pytest.raises(core.Problem, match="old version is back"):
        go()
    assert (app / "bin" / "basalt.exe").read_text() == "old"
    assert (app / "models" / "m.basalt").read_text() == "model" and json.loads((app / "basalt_config.json").read_text()) == {}
    assert sorted(p.name for p in app.parent.iterdir()) == ["app"]


@pytest.mark.parametrize("gpu, why", [("NVIDIA GeForce RTX 4070, 8.9, 591.10", "RTX 50-series"),
                                      ("NVIDIA GeForce RTX 5070, 12.0, 572.16", "too old"), ("", "No NVIDIA")])
def test_setup_refuses_unsupported_pcs(tmp_path, monkeypatch, gpu, why):
    monkeypatch.setattr(core, "run", lambda *a, **k: (0, gpu))
    with pytest.raises(core.Problem, match=why):
        core.Installer(settings(tmp_path), None).check_pc()


def test_first_model_on_an_empty_config(tmp_path, monkeypatch):
    m = core.Models(settings(tmp_path))
    m.dir.mkdir(parents=True)
    (m.dir / "Qwen4-35B-A3B-STQ.basalt").write_bytes(b"x")
    core.write_json(m.config, {"version": 2, "models": [], "server": {"port": 8080}})
    assert m.current() is None
    monkeypatch.setattr(core, "run", lambda *a, **k: (0, ""))
    m.select("Qwen4-35B-A3B-STQ.basalt")
    assert m.read()["models"][0]["ple-io"] == "direct"