"""Runs the real thing in a temporary folder: gets llama.cpp, a small model and OpenCode, and has each of them answer.

    python live_test.py           about 650 MB of downloads
    python live_test.py --chat    also installs Open WebUI, about 2 GB more
    python live_test.py --ollama  asks an Ollama that is already running and has a model
"""
import json
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

import core

MODEL = "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/blob/main/qwen2.5-0.5b-instruct-q4_k_m.gguf"


def ollama():
    with tempfile.TemporaryDirectory() as folder:
        engine, never = core.Ollama(core.Settings(Path(folder) / "settings.json")), threading.Event()
        core.start_all([engine.service], never)
        name, context = engine.for_code()
        ask = {"model": name, "messages": [{"role": "user", "content": "What is the capital of France?"}]}
        reply = core.get_json(engine.url + "/chat/completions", 300, body=ask)["choices"][0]["message"]["content"]
        print(f"Ollama ran {name} with {context} tokens of context and said: {reply}")
        assert "Paris" in reply
        engine.service.stop()
        time.sleep(3)
        assert not core.get_json(engine.base + "/api/ps")["models"], "Stop did not free the model"


def main():
    if "--ollama" in sys.argv:
        return ollama()
    folder = Path(tempfile.mkdtemp(prefix="local-ai-"))
    s = core.Settings(folder / "settings.json")
    for key, name in (("basalt_app", "Basalt/app"), ("llamacpp", "LlamaCpp"), ("openwebui", "OpenWebUI"), ("opencode", "OpenCode")):
        s.data[key] = str(folder / name)
    s.data.update(engine="llamacpp", uv=str(folder / "uv" / f"uv{core.EXE}"), basalt_port=18080, openwebui_port=13000,
                  opencode_port=14096)
    for key, items in core.SUGGESTED.items():
        for title, _, repo, files in items:
            there = {f["name"]: (f["size"], core.total(f) - f["size"]) for f in core.list_hf_files(repo, core.make_engines(s)[key].ext)}
            assert all(there.get(name) == (size, extra) for name, size, extra in files), f"{title} changed on Hugging Face"
    engine, never, start = core.LlamaCpp(s), threading.Event(), time.time()
    say = lambda text: print(f"{time.time() - start:5.0f}s  {text}", flush=True)
    _, webui = core.make_services(s, engine)
    coder = core.Coder(s, engine)
    try:
        if "--chat" in sys.argv:
            core.Installer(s, None, engine).install(never, say=say)
        else:
            engine.prepare(never, say=say)
        for p in core.list_hf_files(MODEL, engine.ext)[0]["parts"]:
            say(f"Getting {p['name']}...")
            core.download(p["url"], engine.dir / p["name"], p["size"], p["sha256"], never)
        engine.select(engine.names()[0])
        core.start_all([engine.service], never, say)
        ask = {"model": engine.alias(), "messages": [{"role": "user", "content": "What is the capital of France?"}]}
        reply = core.get_json(engine.url + "/chat/completions", 300, body=ask)["choices"][0]["message"]["content"]
        say(f"The model said: {reply}")
        assert "Paris" in reply
        coder.install(never, say=say)
        coder.configure()
        core.start_all([coder.service], never, say)
        project = folder / "project"
        project.mkdir()
        assert "/?session=ses_" in coder.link(project)
        say("OpenCode opened a project.")
        if "--chat" in sys.argv:
            core.start_all([webui], never, say)
            say("Open WebUI is ready.")
            con = sqlite3.connect(webui.root / "data" / "webui.db")
            saved = {k: json.loads(v) for k, v in con.execute("select key, value from config where key like 'system_model.%.enable'")}
            con.close()
            extras = [saved.get(f"system_model.{x}.enable") for x in ("title", "tags", "follow_up")]
            assert extras == [False] * 3, f"Open WebUI did not save that titles, tags and follow-ups are off: {saved}"
        mine = [x for x in (coder.service, webui, engine.service) if x.installed()]
        for x in mine:
            x.stop()
        assert [x.state()[0] for x in mine] == ["off"] * len(mine)
        say("Everything stopped.")
    except BaseException:
        for log in (folder / "logs").glob("*.log"):
            print(f"--- {log.name}", log.read_text("utf-8", "replace")[-3000:], sep="\n")
        raise
    finally:
        for x in (coder.service, webui, engine.service):
            x.stop()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()
