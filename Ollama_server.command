#!/bin/bash
set -u
cd "$(dirname "$0")" || exit 1

fail() {
    printf '\n%s\n' "$1" >&2
    if [[ -t 0 ]]; then read -r -p 'Press Enter to close... ' _; fi
    exit 1
}

PYTHON=python3
if [[ -x .venv/bin/python3 ]]; then PYTHON="$PWD/.venv/bin/python3"; fi
"$PYTHON" -c 'import sys, tkinter, markdown_it, PIL, matplotlib, fitz, docx; assert sys.version_info >= (3, 10)' || fail 'Install Python 3.10+ with Tkinter, then: python3 -m venv .venv && .venv/bin/python3 -m pip install -r requirements-desktop.txt'
"$PYTHON" app.py
STATUS=$?
if [[ $STATUS -ne 0 ]]; then fail "Ollama_server exited with an error ($STATUS)."; fi
