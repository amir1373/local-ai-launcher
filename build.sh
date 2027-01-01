#!/bin/sh
# Builds LocalAI-linux-<cpu>.tar.gz into this folder. Needs Python 3.12 or newer with Tk (on Ubuntu: python3-venv and python3-tk).
set -e
cd "$(dirname "$0")"
py=.venv/bin/python
[ -x $py ] || { python3 -m venv .venv; $py -m pip install -r requirements.txt; }
$py -m PyInstaller --noconfirm --clean --onefile --name LocalAI --add-data "$PWD/assets:assets" --collect-data customtkinter \
    --hidden-import PIL._tkinter_finder --distpath . --workpath build --specpath build --log-level WARN app.py
case "$(uname -m)" in aarch64) cpu=arm64 ;; *) cpu=x64 ;; esac
tar czf "LocalAI-linux-$cpu.tar.gz" LocalAI
