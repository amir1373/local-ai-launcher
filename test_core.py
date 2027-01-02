import hashlib
import http.server
import json
import socket
import time
import sqlite3
import sys
import tarfile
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
    # Windows cannot move a file that is open, so the new lines go after the old ones.
    assert log.read_bytes().split() == ([b"old", b"hello"] if core.WIN else [b"hello"])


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


def coder(tmp_path):
    s = settings(tmp_path)
    s.data["opencode"] = str(tmp_path / "OpenCode")
    m = core.Models(s)
    m.dir.mkdir(parents=True, exist_ok=True)
    core.write_json(m.config, {"version": 2, "models": [{"model": "models/a.basalt", "alias": "a", "max-context": 65536}]})
    return core.Coder(s, m)


def test_opencode_only_gets_the_local_model_and_asks_first(tmp_path):
    c = coder(tmp_path)
    c.configure()
    cfg = json.loads((tmp_path / "OpenCode/config/opencode/opencode.json").read_text())
    assert cfg["model"] == "basalt/a"
    assert cfg["providers"]["basalt"]["settings"]["baseURL"] == "http://127.0.0.1:8080/v1"
    assert cfg["providers"]["basalt"]["models"]["a"]["limit"] == {"context": 65536, "output": 16384}
    assert [(p["resource"], p["effect"]) for p in cfg["policies"]] == [("*", "deny"), ("basalt", "allow")]
    assert cfg["permissions"][0] == {"action": "*", "resource": "*", "effect": "ask"}
    assert not {"edit", "shell", "webfetch", "websearch", "external_directory"} & {p["action"] for p in cfg["permissions"]}


def test_opencode_keeps_its_password_and_files_in_its_own_folder(tmp_path):
    c = coder(tmp_path)
    c.configure()
    again = coder(tmp_path)
    assert len(c.service.env["OPENCODE_PASSWORD"]) > 30
    assert again.service.env["OPENCODE_PASSWORD"] == c.service.env["OPENCODE_PASSWORD"]
    assert all(v.startswith(str(tmp_path)) for k, v in c.service.env.items() if k.startswith("XDG_"))


def test_code_folders(tmp_path):
    c = coder(tmp_path)
    for bad in (tmp_path.anchor, core.Path.home(), tmp_path / "gone"):
        with pytest.raises(core.Problem):
            c.check_folder(bad)
    assert c.check_folder(tmp_path) == tmp_path
    for i in (1, 2, 3, 4, 5, 6, 7, 3):
        c.remember(tmp_path / str(i))
    assert [core.Path(f).name for f in c.s["code_folders"]] == ["3", "7", "6", "5", "4", "2"]


def test_opencode_install(tmp_path, monkeypatch):
    c = coder(tmp_path)
    assert not c.current()

    def fake(url, dest, size, digest, cancel, progress):
        core.Path(dest).parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(f"opencode{core.EXE}", b"new")
        return dest
    monkeypatch.setattr(core, "download", fake)
    c.install(threading.Event())
    assert c.current() and c.exe.read_bytes() == b"new" and not (tmp_path / "OpenCode/opencode.download").exists()


def test_delete_model(tmp_path):
    c = coder(tmp_path)
    m = c.models
    for n in ("a", "b"):
        (m.dir / f"{n}.basalt").write_bytes(b"x")
    with pytest.raises(core.Problem, match="running"):
        m.delete("a.basalt", in_use=True)
    m.delete("b.basalt", in_use=True)
    assert [p.name for p in m.files()] == ["a.basalt"] and m.current() == "a.basalt"
    m.delete("a.basalt")
    assert m.files() == [] and m.current() is None


def test_self_update_swaps_only_a_version_that_starts(tmp_path, monkeypatch):
    exe = tmp_path / f"LocalAI{core.EXE}"
    exe.write_bytes(b"old")
    u = core.SelfUpdate("0.3.0", exe)

    def fake(url, dest, *a):
        if core.WIN:
            core.Path(dest).write_bytes(b"new")
        else:
            (tmp_path / "x").write_bytes(b"new")
            with tarfile.open(dest, "w:gz") as t:
                t.add(tmp_path / "x", "LocalAI")
            (tmp_path / "x").unlink()
        return core.Path(dest)
    monkeypatch.setattr(core, "download", fake)
    rel = {"url": "", "size": 1, "sha256": ""}
    monkeypatch.setattr(core, "run", lambda *a, **k: (1, ""))
    with pytest.raises(core.Problem, match="nothing was changed"):
        u.install(rel, threading.Event())
    assert exe.read_bytes() == b"old" and [p.name for p in tmp_path.iterdir()] == [exe.name]
    monkeypatch.setattr(core, "run", lambda *a, **k: (0, ""))
    u.install(rel, threading.Event())
    assert exe.read_bytes() == b"new" and u.old.read_bytes() == b"old"
    u.clean()
    assert not u.old.exists()


def test_self_update_needs_a_newer_release_with_a_checksum(monkeypatch):
    def release(tag, digest="sha256:ab"):
        asset = {"name": core.SelfUpdate.ASSET, "digest": digest, "browser_download_url": "u", "size": 1}
        monkeypatch.setattr(core, "get_json", lambda *a, **k: {"tag_name": tag, "assets": [asset], "html_url": "p"})
        return core.SelfUpdate("0.3.0").latest()
    assert release("v0.3.0") is None and release("v0.2.9") is None and release("v0.4.0", None) is None
    assert release("v0.10.0")["sha256"] == "ab"


def llama(tmp_path, *names):
    s = settings(tmp_path)
    s.data["llamacpp"] = str(tmp_path / "LlamaCpp")
    e = core.LlamaCpp(s)
    e.dir.mkdir(parents=True)
    for n in names:
        (e.dir / n).write_bytes(b"12345")
    return e


def test_llamacpp_models(tmp_path):
    e = llama(tmp_path, "A-Q4_K_M.gguf", "B-00001-of-00002.gguf", "B-00002-of-00002.gguf", "C-00001-of-00003.gguf")
    assert e.names() == ["A-Q4_K_M.gguf", "B-00001-of-00002.gguf"] and e.current() is None
    e.select("B-00001-of-00002.gguf")
    e.set_context(65536)
    cmd = [str(c) for c in e.service.cmd]
    assert cmd[cmd.index("-m") + 1].endswith("B-00001-of-00002.gguf") and cmd[cmd.index("-c") + 1] == "65536"
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1" and cmd[cmd.index("--cors-origins") + 1] == "localhost"
    assert e.for_code() == ("b", 65536) and e.size(e.current()) == 10
    e.delete("B-00001-of-00002.gguf")
    assert e.names() == ["A-Q4_K_M.gguf"] and e.current() is None
    assert sorted(p.name for p in e.dir.iterdir()) == ["A-Q4_K_M.gguf", "C-00001-of-00003.gguf"]


def test_gguf_files_on_hugging_face(monkeypatch):
    def item(path, size):
        return {"path": path, "size": size, "lfs": {"oid": "aa"}}
    tree = [item("big/M-Q8-00001-of-00002.gguf", 5), item("big/M-Q8-00002-of-00002.gguf", 4), item("M-Q4_K_M.gguf", 3),
            item("mmproj-F16.gguf", 1), item("M.basalt", 1)]
    monkeypatch.setattr(core, "get_json", lambda *a, **k: tree)
    files = core.list_hf_files("o/m", ".gguf")
    assert [(f["name"], f["size"], len(f["parts"])) for f in files] == [("M-Q4_K_M.gguf", 3, 1), ("M-Q8-00001-of-00002.gguf", 9, 2)]
    one = core.list_hf_files("https://huggingface.co/o/m/blob/main/big/M-Q8-00002-of-00002.gguf", ".gguf")
    assert len(one) == 1 and len(one[0]["parts"]) == 2
    assert [f["name"] for f in core.list_hf_files("o/m")] == ["M.basalt"]


def test_best_gguf():
    files = [{"name": n, "size": s * core.GB} for n, s in (("m-Q2_K.gguf", 10), ("m-Q4_K_M.gguf", 17), ("m-Q8_0.gguf", 30), ("m-BF16.gguf", 35))]
    pick = lambda vram, ram: files[core.best_gguf(files, vram * core.GB, ram * core.GB)]["name"]
    assert pick(8, 32) == "m-Q4_K_M.gguf" and pick(48, 32) == "m-Q8_0.gguf" and pick(0, 8) == "m-Q2_K.gguf"


def test_fit_and_suggestions(tmp_path):
    s = core.Settings(tmp_path / "settings.json")
    gb = core.GB
    llama, basalt = core.LlamaCpp(s), core.Models(s)
    fit = lambda e, name, size, vram, ram: e.fit({"name": name, "size": size * gb}, vram * gb, ram * gb)
    assert fit(llama, "a-26B-A4B-Q4_K_M.gguf", 16, 8, 32) == "good"
    assert fit(llama, "a-27B-Q4_K_M.gguf", 16, 8, 32) == "tight"  # not a mixture of experts, so slow in RAM
    assert fit(llama, "a-4B-Q4_K_M.gguf", 3, 0, 8) == "good"
    assert fit(llama, "a-26B-A4B-Q4_K_M.gguf", 16, 0, 16) == "big"
    assert fit(llama, "a.gguf", 1, 0, 0) == ""
    assert fit(basalt, "Qwen4-35B-STQ-8GB.basalt", 25, 8, 32) == "good"
    assert fit(basalt, "Qwen4-35B-STQ-8GB.basalt", 23, 8, 16) == "tight"
    assert fit(basalt, "Qwen4-35B-STQ-12GB-16GB.basalt", 25, 8, 32) == "big"
    assert fit(basalt, "Qwen4-35B-STQ-8GB-v4.basalt", 24, 8, 32) == ""

    names = lambda e, vram, ram: [x[3]["name"] for x in e.suggestions(vram * gb, ram * gb)]
    assert [names(basalt, v, 32)[0].split("-")[5] for v in (8, 12, 16, 24)] == ["8GB.basalt", "12GB.basalt", "16GB.basalt", "24GB.basalt"]
    assert len(names(llama, 8, 32)) == 4
    assert names(llama, 0, 8) == ["Qwen3.5-9B-Q4_K_M.gguf", "Qwen3.5-4B-Q4_K_M.gguf"]
    assert core.Ollama(s).suggestions(8 * gb, 32 * gb) == []


def test_helper_files_are_not_models():
    hit = lambda p: bool(core.HELPER.search(p))
    assert hit("mmproj-F16.gguf") and hit("MTP/dflash-Qwen4-Q4_K_M.gguf") and hit("mtp-a.gguf")
    assert not hit("Qwen3.6-35B-A3B-MTP-Q4_K_M.gguf") and not hit("UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf")


def test_picture_files(tmp_path, monkeypatch):
    def tree(*names):
        monkeypatch.setattr(core, "get_json", lambda *a, **k: [
            {"path": n, "size": 10 + i, "lfs": {"oid": "x"}} for i, n in enumerate(names)])
    tree("mmproj-BF16.gguf", "mmproj-F16.gguf", "mmproj-F32.gguf", "a-Q4_K_M.gguf")
    f, = core.list_hf_files("a/b", ".gguf")
    assert f["vision"]["name"] == "mmproj-F16.gguf" and f["size"] == 13 and core.total(f) == 24
    tree("a-Q4_K_M.gguf")
    assert core.list_hf_files("a/b", ".gguf")[0]["vision"] is None

    s = core.Settings(tmp_path / "settings.json")
    s.data["llamacpp"] = str(tmp_path / "l")
    e = core.LlamaCpp(s)
    e.dir.mkdir(parents=True)
    for n in ("a.gguf", "b.gguf", "a.gguf.mmproj"):
        (e.dir / n).write_bytes(b"12345")
    assert e.names() == ["a.gguf", "b.gguf"] and e.sees("a.gguf") and not e.sees("b.gguf") and e.size("a.gguf") == 10
    e.select("a.gguf")
    assert e.service.cmd[-2:] == ["--mmproj", e.dir / "a.gguf.mmproj"]
    e.select("b.gguf")
    assert "--mmproj" not in e.service.cmd
    e.delete("a.gguf")
    assert [p.name for p in e.dir.iterdir()] == ["b.gguf"]


@pytest.mark.skipif(not core.WIN, reason="Windows only")
def test_start_with_windows():
    name = "Local AI test"
    try:
        assert not core.starts_with_windows(name)
        core.start_with_windows(True, r"C:\My Apps\LocalAI.exe", name)
        assert core.starts_with_windows(name)
        assert core.read_user_registry(core.RUN_KEY, name) == r'"C:\My Apps\LocalAI.exe" --tray'
    finally:
        core.start_with_windows(False, "", name)
    assert not core.starts_with_windows(name) and core.read_user_registry(core.RUN_KEY, name) is None


def chats(tmp_path, name, *titles):
    """A stand-in for Open WebUI's folder, with its database still open as it is after a crash."""
    web = core.Service("Open WebUI", tmp_path / name, [], 1, tmp_path / "x.log")
    lib = web.root / "venv" / "Lib" / "site-packages" / "open_webui-0.14.3.dist-info"
    lib.mkdir(parents=True)
    (web.root / "data" / "uploads").mkdir(parents=True)
    (web.root / "data" / "uploads" / "file.txt").write_text(name)
    con = sqlite3.connect(web.root / "data" / "webui.db")
    con.execute("pragma journal_mode=wal")
    con.execute('create table "user"(id)'), con.execute("create table chat(title)")
    con.executemany("insert into chat values(?)", [(t,) for t in titles])
    con.commit()
    con.close()
    return core.ChatBackup(web)


def titles(b):
    con = sqlite3.connect(b.data / "webui.db")
    try:
        return [t for t, in con.execute("select title from chat")]
    finally:
        con.close()


def test_chat_backup(tmp_path, monkeypatch):
    never, zip_file = threading.Event(), tmp_path / "chats.zip"
    a, b = chats(tmp_path, "a", "one", "two"), chats(tmp_path, "b", "other")
    (a.data / "cache").mkdir()
    (a.data / "cache" / "big").write_text("x")
    a.save(zip_file, never)
    assert sorted(zipfile.ZipFile(zip_file).namelist()) == [core.ChatBackup.MARK, "uploads/file.txt", "webui.db"]
    before = b.restore(zip_file, never)
    assert titles(b) == ["one", "two"] and (b.data / "uploads" / "file.txt").read_text() == "a"
    assert (before / "uploads" / "file.txt").read_text() == "b" and not (b.data / "restore.tmp").exists()
    assert not list(tmp_path.glob("*.part")) and not (a.data / "webui.backup.tmp").exists()

    # A failure while the files are swapped puts everything back.
    c, real = chats(tmp_path, "c", "mine"), core.os.replace
    for bad in ("uploads", "webui.db"):
        for stage in ("out", "in"):
            def replace(src, dst):
                leaving = "before-restore" in str(dst)
                if core.Path(src).name == bad and (leaving if stage == "out" else "restore.tmp" in str(src)):
                    raise OSError("disk trouble")
                real(src, dst)
            monkeypatch.setattr(core.os, "replace", replace)
            with pytest.raises(core.Problem, match="disk trouble"):
                c.restore(zip_file, never)
            monkeypatch.setattr(core.os, "replace", real)
            assert titles(c) == ["mine"] and (c.data / "uploads" / "file.txt").read_text() == "c", (bad, stage)


def test_bad_chat_backups(tmp_path):
    never, zip_file = threading.Event(), tmp_path / "x.zip"
    b = chats(tmp_path, "b", "mine")
    mark = json.dumps({"format": 1, "open_webui": [0, 14, 3]})
    newer = json.dumps({"format": 1, "open_webui": [9, 0, 0]})
    good = (b.data / "webui.db").read_bytes()
    for files, message in (({"a.txt": "x"}, "not a Local AI"), ({core.ChatBackup.MARK: newer, "webui.db": good}, "newer version"),
                           ({core.ChatBackup.MARK: mark, "webui.db": b"junk" * 999}, "damaged"),
                           ({core.ChatBackup.MARK: mark}, "damaged"),
                           ({core.ChatBackup.MARK: mark, "webui.db": good, "../evil.txt": "x"}, "do not belong"),
                           ({core.ChatBackup.MARK: mark, "webui.db": good, "uploads/../../evil.txt": "x"}, "do not belong"),
                           ({core.ChatBackup.MARK: mark, "webui.db": good, "cache/x": "x"}, "do not belong")):
        with zipfile.ZipFile(zip_file, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        with pytest.raises(core.Problem, match=message):
            b.restore(zip_file, never)
        assert titles(b) == ["mine"] and not (tmp_path / "evil.txt").exists() and not (b.data / "restore.tmp").exists()
    zip_file.write_text("not a zip")
    with pytest.raises(core.Problem, match="not a Local AI"):
        b.restore(zip_file, never)


def test_listening_gives_up_fast():
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
        assert core.listening(port)
    start = time.time()
    assert not core.listening(port) and time.time() - start < 1


def test_card_memory(monkeypatch):
    def cards(*sizes):
        core.card_memory.cache_clear()
        monkeypatch.setattr(core, "WIN", True)
        monkeypatch.setattr(core, "windows_cards", lambda: [("x", n) for n in sizes])
        return core.card_memory()
    try:
        assert cards() == 0 and cards(512 * 1024 ** 2, 0) == 0  # only what is built into the processor
        assert cards(512 * 1024 ** 2, 16 * core.GB, 8 * core.GB) == 16 * core.GB
    finally:
        core.card_memory.cache_clear()


def test_note_speed(tmp_path):
    s = core.Settings(tmp_path / "settings.json")
    s.data["llamacpp"] = str(tmp_path / "l")
    e = core.LlamaCpp(s)
    assert e.note_speed(100, 40) is None  # no model
    e.dir.mkdir(parents=True)
    for n in ("a.gguf", "b.gguf"):
        (e.dir / n).write_bytes(b"1")
    e.select("a.gguf")
    assert [e.note_speed(*x) for x in ((100, 40), (100, 44), (5, 900), (100, 30), (100, 6), (100, 25), (100, 6))] == [None] * 7
    assert e.note_speed(100, 6) == 44 and core.LlamaCpp(s).read()["best"] == {"a.gguf": 44} and e.note_speed(100, 43) is None
    e.select("b.gguf")
    assert e.note_speed(100, 6) is None and e.note_speed(100, 6) is None  # its own usual speed
    assert e.current() == "b.gguf"


@pytest.mark.skipif(not core.WIN, reason="Windows only")
def test_windows_lists_its_cards():
    assert all(name and own >= 0 for name, own in core.windows_cards())


def test_hide_private(monkeypatch):
    monkeypatch.setattr(core.Path, "home", lambda: core.Path("/home/janedoe"))
    monkeypatch.setattr(core.platform, "node", lambda: "JANES-PC")
    log = (r'load C:\Users\janedoe\x and C:\\Users\\JaneDoe\\y on janes-pc for jane@example.com key sk-abcdefghijkl '
           'GET /?session=ses_1#pair=SECRET1 "token": "SECRET2", Authorization: Bearer SECRET3 | 25 tokens per second, prompt_tokens=12')
    out = core.hide_private(log)
    assert not any(x in out.lower() for x in ("janedoe", "janes-pc", "example.com", "abcdefgh", "secret"))
    assert "25 tokens per second" in out and "prompt_tokens=12" in out and r"C:\Users\[hidden]\x" in out


def fake_server(answers):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if "Content-Length" in self.headers:
                self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps(answers.get(self.path, {})).encode()
            self.send_response(200 if self.path in answers else 404)
            self.end_headers()
            self.wfile.write(body)
        do_POST = do_GET

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def test_ollama(tmp_path):
    answers = {"/api/tags": {"models": [{"name": "nomic-embed-text:latest"}, {"name": "big:cloud", "remote_host": "https://ollama.com"},
                                        {"name": "qwen:8b"}, {"name": "llama:3b"}]},
               "/api/generate": {"done": True}, "/api/ps": {"models": [{"name": "llama:3b", "context_length": 4096}]}}
    web = fake_server(answers)
    s = settings(tmp_path)
    s.data["ollama_port"] = web.server_port
    e = core.Ollama(s)
    assert e.current() is None and e.service.state() == ("ready", None)
    assert e.names() == ["qwen:8b", "llama:3b"] and e.current() == "qwen:8b"
    e.select("llama:3b")
    with pytest.raises(core.Problem, match="only 4K"):
        e.for_code()
    answers["/api/ps"]["models"][0]["context_length"] = 65536
    assert e.for_code() == ("llama:3b", 65536)
    web.shutdown()
    web.server_close()
    assert e.service.state() == ("off", None) and e.names() == []
    with pytest.raises(core.Problem, match="Ollama is not running"):
        core.start_all([e.service], threading.Event())


def test_strata(tmp_path):
    answers = {"/health": {"loaded": False}, "/v1/models": {"data": [{"id": "hy4", "context_length": 131072}]}}
    web = fake_server(answers)
    s = settings(tmp_path)
    s.data.update(strata_port=web.server_port, basalt_port=web.server_port)
    e = core.Strata(s)
    assert e.service.state() == ("off", None)
    answers["/health"]["loaded"] = True
    assert e.service.state() == ("ready", None) and e.current() == "hy4" and e.for_code() == ("hy4", 131072)
    # Basalt uses the same port by default, and must not take Strata for itself.
    assert core.Models(s).service.state() == ("off", None)
    web.shutdown()


def test_open_webui_follows_the_engine_and_keeps_added_servers(tmp_path):
    s = settings(tmp_path)
    s.data.update(openwebui=str(tmp_path / "web"), engine="ollama")
    (tmp_path / "web" / "data").mkdir(parents=True)
    con = sqlite3.connect(tmp_path / "web" / "data" / "webui.db")
    con.execute("create table config (key text, value text, updated_at int)")
    con.execute("insert into config values ('openai.api_base_urls', ?, 1)",
                (json.dumps(["http://127.0.0.1:8080/v1", "https://mine.example/v1"]),))
    con.commit()
    core.make_services(s)[1].point()
    urls = lambda: json.loads(con.execute("select value from config").fetchone()[0])
    assert urls() == ["http://127.0.0.1:11434/v1", "https://mine.example/v1"]
    s.data["engine"] = "llamacpp"
    core.make_services(s)[1].point()
    assert urls() == ["http://127.0.0.1:8080/v1", "https://mine.example/v1"]
    con.close()


def test_only_a_new_open_webui_starts_without_background_requests(tmp_path, monkeypatch):
    s = settings(tmp_path)
    s.data.update(openwebui=str(tmp_path / "web"), openwebui_port=1)
    web, db, seen = core.make_services(s)[1], tmp_path / "web" / "data" / "webui.db", []
    web.cmd[0].parent.mkdir(parents=True)
    web.cmd[0].touch()
    db.parent.mkdir(parents=True)
    monkeypatch.setattr(core.psutil, "net_connections", lambda kind: [])
    monkeypatch.setattr(core.subprocess, "Popen", lambda cmd, env, **k: seen.append([env.get(x) for x in web.EXTRAS]))
    for key in web.EXTRAS:
        monkeypatch.delenv(key, raising=False)
    off, untouched = ["false"] * 3, [None] * 3
    web.start()
    con = sqlite3.connect(db)
    con.execute("create table config (key text, value text, updated_at int)")
    con.commit()
    web.start()  # the first start was cut short
    con.execute('create table "user" (id text)')
    con.commit()
    web.start()  # no login yet
    assert seen == [off] * 3
    con.execute("insert into \"user\" values ('me')")
    con.commit()
    web.start()
    assert seen[3:] == [untouched]
    con.close()
    db.write_bytes(b"junk" * 999)
    assert not web.new()


def test_opencode_follows_the_engine(tmp_path):
    e = llama(tmp_path, "A-Q4_K_M.gguf")
    e.select("A-Q4_K_M.gguf")
    e.s.data["opencode"] = str(tmp_path / "OpenCode")
    core.Coder(e.s, e).configure()
    cfg = json.loads((tmp_path / "OpenCode/config/opencode/opencode.json").read_text())
    assert cfg["model"] == "llamacpp/a-q4-k-m" and list(cfg["providers"]) == ["llamacpp"]
    assert [(p["resource"], p["effect"]) for p in cfg["policies"]] == [("*", "deny"), ("llamacpp", "allow")]


class FakeService:
    stopped = False

    def stop(self):
        self.stopped = True


def fake_install(tmp_path, monkeypatch, fail):
    s = settings(tmp_path)
    app = Path(s["basalt_app"])
    (app / "bin").mkdir(parents=True)
    (app / "models").mkdir()
    (app / "bin" / f"basalt{core.EXE}").write_text("old")
    (app / "bin" / core.Installer.LIBS[0]).write_text("dll")
    (app / "models" / "m.basalt").write_text("model")
    (app / "basalt_config.json").write_text("{}")

    def fake_download(url, dest, *a):
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr(f"basalt-v9/bin/basalt{core.EXE}", "new")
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
    assert (app / "bin" / f"basalt{core.EXE}").read_text() == "new"
    assert (app / "bin" / core.Installer.LIBS[0]).exists()
    assert (app / "models" / "m.basalt").read_text() == "model" and (app / "basalt_config.json").exists()
    assert (app.parent / "app-previous" / "bin" / f"basalt{core.EXE}").read_text() == "old"
    assert not (app.parent / "update").exists()


def test_failed_update_rolls_back(tmp_path, monkeypatch):
    u, app, go = fake_install(tmp_path, monkeypatch, fail=True)
    with pytest.raises(core.Problem, match="old version is back"):
        go()
    assert (app / "bin" / f"basalt{core.EXE}").read_text() == "old"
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