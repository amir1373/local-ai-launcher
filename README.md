<p align="center"><img src="assets/logo.png" width="96" alt=""></p>
<h1 align="center">Local AI</h1>
<p align="center">Chat and code with an AI model on your own PC. One small app for Windows and Ubuntu.</p>
<p align="center"><a href="https://amir1373.github.io/local-ai-launcher/">Download page</a></p>

![The Local AI home page, with a Start button and live usage graphs](docs/home.png)

Local AI sets up and runs three open source programs for you:

- **A model engine.** [Basalt](https://github.com/jesdga95/basalt) on NVIDIA RTX 50 cards, or [llama.cpp](https://github.com/ggml-org/llama.cpp) on nearly everything else. It can also use [Ollama](https://github.com/ollama/ollama) or [Strata](https://github.com/Niko1221/Strata) if you already have one of them.
- **[Open WebUI](https://github.com/open-webui/open-webui)**, a chat page in your browser.
- **[OpenCode](https://github.com/anomalyco/opencode)**, a coding assistant in your browser that reads, edits and runs code in a folder you choose.

## What it does

- **Sets everything up** with one button, in one folder.
- **Starts and stops** everything, with no console windows. On Windows it can stay beside the clock.
- **Opens a project to code in.** Press **Code**, choose a folder, and ask for changes. OpenCode uses only your local model and asks before it edits a file or runs a command.
- **Switches engines** from a menu. The chat page and OpenCode follow.
- **Suggests models for your PC.** Each has one **Download** button that also checks and loads it.
- **Adds any other model from a link.** Paste a Hugging Face page and pick a file. Every file shows whether it fits your PC. Interrupted downloads continue where they stopped.
- **Reads pictures.** Gemma 4 and the Qwen3.5 models in the suggestions come with the extra file this needs, so you can add a picture to a chat. For other llama.cpp models, the app gets that file too when the model page has one.
- **Works with other apps.** The **Code** page shows the address and model name to paste into editor extensions and other tools.
- **Shows live usage:** processor, memory and reply speed, plus load, memory and temperature for NVIDIA cards.
- **Sets the context size**, which is how much of a chat the model can hold.
- **Warns you when memory runs low** with Basalt, and names the programs using the most.
- **Backs up your chats** to one file, and restores them.
- **Can start with Windows,** beside the clock and without loading a model. This is off until you turn it on.
- **Updates itself and Basalt.** If a new version does not start, the old one stays.
- **Shows the logs**, with warnings and errors in color. **Copy** leaves out your user name, emails and keys.

Your chats and code stay on your PC unless you turn on something that goes online, such as web search. What this app starts listens only on `127.0.0.1`, so other devices cannot reach it. Open WebUI accepts requests only from its own page, and OpenCode needs a password that the app fills in for you.

## Which engine?

| Engine | Works on | Models | Who installs it |
|---|---|---|---|
| Basalt | NVIDIA RTX 50 cards, driver 580 or newer. On Linux, Ubuntu 24.04 or newer. | `.basalt` | This app |
| llama.cpp | NVIDIA, AMD and Intel cards, or just the processor | `.gguf` | This app |
| Ollama | Wherever Ollama runs | The ones in your Ollama | You |
| Strata | Wherever Strata runs | The one open in Strata | You |

The app picks Basalt when your card supports it and llama.cpp when it does not. You can change it at the top of the **Models** page.

## What you need

- Windows 10 or 11 (64-bit), or Ubuntu 22.04 or newer on x64 or ARM64
- About 8 GB of disk space, plus the model (up to 25 GB for the large ones)
- 32 GB of RAM for the larger models below. Small models need much less.

## Get started

### Windows

1. Download `LocalAI.exe` from the [latest release](../../releases/latest) and put it in its own folder on a drive with plenty of space. Everything is installed in that folder.
2. Open it. The `.exe` is not code-signed, so Windows may warn you the first time.

### Ubuntu

Download the file for your processor from the [latest release](../../releases/latest), then run this once in the download folder. For ARM64, replace `x64` with `arm64`.

```sh
mkdir -p ~/LocalAI && tar xzf LocalAI-linux-x64.tar.gz -C ~/LocalAI && ~/LocalAI/LocalAI
```

After that, **Local AI** is in your applications menu.

### Then, on both

1. Press **Set up**. This takes a few minutes.
2. On the **Models** page, press **Download** next to a suggestion. The blue one is the most capable that fits your PC.
3. When it has loaded, press **Open chat** or **Code**. Open WebUI asks you to create a login, which is stored only on your PC.

![The Models page, with suggested models that fit the PC](docs/models.png)

## Good to know

- **Keep chat backups private.** The file is not encrypted. It holds your chats, your login and any keys you saved in Open WebUI. Only restore backups you made yourself. A restore keeps what was there before in a `before-restore` folder in `OpenWebUI/data`.
- **Chat titles, tags and follow-up questions are off** in new installs, because small models that think first can take minutes to write them, and your next reply has to wait. To turn them on, open **Settings > System Model** in Open WebUI. If you installed Local AI before this change, you can turn them off there.
- **Coding needs room.** Use a context size of 64K or more if your memory allows it. Small models make mistakes, so read the changes before you keep them.
- **Only open projects you trust.** A project can hold its own `opencode.json`, which can change what OpenCode asks about.
- **Allow always** in OpenCode stops it from asking about similar actions. **Allow once** is safer.
- **Ollama:** the app lists only models that run on your PC. To code with one, set the context length in Ollama's settings to 32K or more. **Stop** frees the model's memory but leaves Ollama running.
- **Strata:** open it and load a model first. The app expects it on port 8080 without an API key. You can change the port with `strata_port` in `settings.json`.
- **"Fits your PC" is an estimate** from the file's size and name, your RAM, and your graphics card's own memory. Graphics built into the processor do not count, and on Ubuntu neither do Intel cards, so a model may run better than it says there.
- **Out of memory?** Close other programs, such as your browser, or pick a smaller context size or model.
- **Already have Basalt and Open WebUI?** Edit `settings.json` next to the app and set `basalt_app`, `uv` and `openwebui` to your folders. The file appears after setup or after you change a setting. You can also create it yourself.
- **To uninstall,** turn off **Start with Windows**, stop everything and delete the folder. Basalt also keeps a small cache in `.cache/basalt` in your user folder. On Ubuntu, also delete `~/.local/share/applications/local-ai.desktop` and `~/.local/share/icons/local-ai.png`.

`LocalAI.exe --start` opens the app and starts everything. `LocalAI.exe --stop` stops everything without opening a window. `LocalAI.exe --tray` opens the app beside the clock. On Ubuntu, use `LocalAI` instead.

### What has been tested

Before each release, llama.cpp, OpenCode and Open WebUI are installed, started and stopped for real on Windows, Ubuntu x64 and Ubuntu ARM64, using the processor only. Ollama is tested for real on Ubuntu x64. Basalt is tested by hand on Windows with an RTX 50 laptop card.

Not tested yet: Basalt on Linux, and llama.cpp on AMD and Intel cards. Strata was tested only against a stand-in. Reports are welcome.

## What it downloads

| What | From | Check |
|---|---|---|
| Basalt | GitHub releases | SHA-256 from GitHub |
| NVIDIA cuBLAS, for Basalt | NVIDIA's download site | SHA-256 fixed in the code |
| llama.cpp | GitHub releases | SHA-256 fixed in the code |
| OpenCode | GitHub releases | SHA-256 fixed in the code |
| uv | GitHub releases | SHA-256 fixed in the code |
| Open WebUI | PyPI, through uv | uv's own checks |
| Models | Hugging Face | SHA-256 from Hugging Face |
| New versions of this app | GitHub releases | SHA-256 from GitHub |

A matching checksum means the file arrived intact. It does not mean a model is safe or accurate, so choose models from people you trust. Each program and model has its own license.

## Build it yourself

You need Python 3.12 or newer. On Ubuntu you also need `python3-venv` and `python3-tk`.

```sh
git clone https://github.com/amir1373/local-ai-launcher
cd local-ai-launcher
```

Then run `.\build.ps1` on Windows or `./build.sh` on Ubuntu. To run the tests, use `.venv\Scripts\python -m pytest` or `.venv/bin/python -m pytest`.

| File | What is in it |
|---|---|
| `app.py` | The window |
| `core.py` | Engines, services, downloads, setup and updates |
| `tray.py`, `tray_linux.py` | The icon beside the clock, and keeping the app to one window |
| `test_core.py`, `test_app.py` | Tests |
| `live_test.py` | Downloads the real programs and a small model, and has each of them answer |
| `make_logo.py` | Draws the logo and icon |
| `docs/` | The download page and its pictures |

## Contributing

Bug reports and pull requests are welcome. For a bug, [fill in the form](../../issues/new/choose) and add the lines around the error from the **Logs** page. If it works on an AMD or Intel card, please say so there too. The **Copy** button on the **Logs** page hides your user name, emails and keys, but check the text before you post it.

## License

[MIT](LICENSE). This is an independent project. It is not affiliated with Basalt, llama.cpp, Ollama, Strata, Open WebUI, OpenCode, NVIDIA or Hugging Face.
