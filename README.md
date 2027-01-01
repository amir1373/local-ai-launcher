<p align="center"><img src="assets/logo.png" width="96" alt=""></p>
<h1 align="center">Local AI</h1>
<p align="center">Run a private AI chat on your own Windows PC. One small app, no terminal.</p>
<p align="center"><a href="https://amir1373.github.io/local-ai-launcher/">Download page</a></p>

![The Local AI home page, with a Start button and live usage graphs](docs/home.png)

Local AI sets up and runs two open source programs for you:

- **[Basalt](https://github.com/jesdga95/basalt)** runs the model on your NVIDIA graphics card.
- **[Open WebUI](https://github.com/open-webui/open-webui)** gives you a chat page in your browser.

## What it does

- **Sets everything up** with one button, in one folder.
- **Starts and stops** both programs, with no console windows.
- **Shows live usage:** graphics card, memory, temperature, processor and reply speed.
- **Adds models from a link.** Paste a Hugging Face page, pick a file, and it downloads, checks and loads it. Interrupted downloads continue where they stopped.
- **Sets the context size**, which is how much of a chat the model can hold.
- **Warns you when memory runs low**, and names the programs using the most.
- **Updates Basalt** from its official releases. If the new version fails its checks, the old one comes back.
- **Shows the logs** of both programs, with warnings and errors in color.

Your chats stay on your PC. Both programs listen only on `127.0.0.1`, so other devices cannot reach them. Open WebUI accepts requests only from its own page, not from other websites open in your browser.

## What you need

- Windows 10 or 11, 64-bit
- An NVIDIA **RTX 50-series** (Blackwell) card with driver 580 or newer. Basalt does not run on older cards.
- About 8 GB of disk space, plus the model (often around 25 GB)
- 32 GB of RAM for the models suggested below

## Get started

1. Download `LocalAI.exe` from the [latest release](../../releases/latest) and put it in its own folder on a drive with plenty of space. Everything is installed in that folder.
2. Open it and press **Set up**. This takes a few minutes.
3. On the **Models** page, paste a link and press **Find files**. For an 8 GB card, try `Qwen4-35B-A3B-STQ-2.500bpw-8GB.basalt` from `https://huggingface.co/florian862-art/Qwen4-35B-A3B-STQ-Basalt`.
4. Press **Download and load**, then **Open chat**. Open WebUI asks you to create a login, which is stored only on your PC.

The `.exe` is not code-signed, so Windows may warn you the first time. You can also [build it yourself](#build-it-yourself).

![The Models page, with files found from a Hugging Face link](docs/models.png)

## Good to know

- **Only `.basalt` files work.** Basalt cannot run GGUF or safetensors files.
- **Names show the card size.** `8GB` in a file name means it is made for an 8 GB card. The app warns you when a file looks too big.
- **Out of memory?** Close other programs, such as your browser, or pick a smaller context size. The model needs a lot of RAM.
- **Already have Basalt and Open WebUI?** Edit `settings.json` next to the app and set `basalt_app`, `uv` and `openwebui` to your folders. The file appears after setup or after you load a model. You can also create it yourself.
- **To uninstall,** stop everything and delete the folder. Basalt also keeps a small cache in `%USERPROFILE%\.cache\basalt`.

`LocalAI.exe --start` opens the app and starts everything. `LocalAI.exe --stop` stops everything without opening a window.

## What it downloads

| What | From | Check |
|---|---|---|
| Basalt | GitHub releases | SHA-256 from GitHub |
| uv | GitHub releases | SHA-256 fixed in the code |
| NVIDIA cuBLAS | NVIDIA's download site | SHA-256 fixed in the code |
| Open WebUI | PyPI, through uv | uv's own checks |
| Models | Hugging Face | SHA-256 from Hugging Face |

A matching checksum means the file arrived intact. It does not mean a model is safe or accurate, so choose models from people you trust. Each program and model has its own license.

## Build it yourself

You need Python 3.12 or newer.

```powershell
git clone https://github.com/amir1373/local-ai-launcher
cd local-ai-launcher
.\build.ps1
```

To run the tests: `.venv\Scripts\python -m pytest`

| File | What is in it |
|---|---|
| `app.py` | The window |
| `core.py` | Services, downloads, models, setup and updates |
| `test_core.py` | Tests |
| `make_logo.py` | Draws the logo and icon |
| `docs/` | The download page and its pictures |

## Contributing

Bug reports and pull requests are welcome. For a bug, include your graphics card, your Windows version and the lines around the error on the **Logs** page. Logs can contain your Windows user name, so check them before you post.

## License

[MIT](LICENSE). This is an independent project. It is not affiliated with Basalt, Open WebUI, NVIDIA or Hugging Face.
