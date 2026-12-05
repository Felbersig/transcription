TRANSCRIPTION
=============

Transcribes French speech from a link (Facebook, YouTube, Instagram...) or a
local audio/video file, even several hours long. Runs fully offline once
installed, with a local web interface.

Model: whisper-large-v3-french-distil-dec16
  https://huggingface.co/bofenghuang/whisper-large-v3-french-distil-dec16
Engine: faster-whisper
  https://github.com/SYSTRAN/faster-whisper


PORTABLE USB INSTALLER
----------------------
  powershell -ExecutionPolicy Bypass -File construire_cle.ps1
      creates cle_usb\ , to copy onto a USB stick

  Option               Size       Install
  (none)               ~4.4 GB    copy only, no internet needed, fast
  -Leger               ~2.1 GB    downloads Python + libraries (+ CUDA if NVIDIA)
  -Leger -SansModele   a few MB   also downloads the model (~2 GB)

On the target PC: double-click INSTALLER.bat (no admin rights needed).
It installs into %LOCALAPPDATA%\Transcription and creates a "Transcription"
shortcut; the USB stick can then be removed. Running the installer again
updates the app without touching existing transcriptions.


USAGE
-----
The shortcut opens http://transcript.localhost (port 8765 if port 80 is busy).
- While transcribing: Pause / Resume, Cancel.
- When done: Edit (bold, underline, highlight, free editing), proper nouns
  shown in green and low-confidence words in red, click a word to replay
  from 2 words before it.
- Download as: plain text, text with timestamps, .srt subtitles, PDF.

The interface is in French.


DEVELOPMENT
-----------
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
  lancer.bat                 starts the app using .venv

The model is downloaded into models\ (git-ignored); transcriptions are
stored in data\ (git-ignored).

Code:
  app/engine.py     transcription, downloading, exports, PDF
  app/server.py     local web server
  app/static/       web interface
  usb/              installer copied onto the USB stick
