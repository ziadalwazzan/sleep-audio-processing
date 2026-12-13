# Sleep Sound Analyzer

Offline tool that turns an all-night phone recording (8-9 h) into a morning overview of the sounds the sleeper made:
**snoring, talking (with transcript), coughs, breathing/gasps, sneezes, laughing, movement/rustles and more**, with a
timeline of the night, counts and minutes per sound type, and a short playable clip for every event.

Everything runs locally on the Raspberry Pi. No cloud, no accounts, no subscription. Nothing is uploaded.

---

## For the AI agent on the Pi: read this part

You are asked to install this project and then, whenever the user copies a new recording to the Pi, run it and tell
them where the report is. Everything you need is below. Do not improvise other tools: use the commands as written.

### 0. What it does (so you can explain it)

1. `ffmpeg` decodes the recording to 16 kHz mono and **streams** it in 60 s chunks (RAM stays tiny; the night is never loaded at once).
2. Short-window loudness (dBFS, 100 ms) is tracked against an **adaptive noise floor** (20th percentile over a 5 min rolling window).
   Anything 8 dB above the floor is a sound event; nearby ones merge (1.5 s), blips < 0.3 s are dropped, 0.5 s padding is kept.
3. A second streaming pass cuts each event out; **YAMNet (TFLite)** labels it (521 AudioSet classes mapped to friendly categories,
   scored by the best frames of the event); the event is saved as a short mp3 clip.
4. Events that look like speech go through **whisper.cpp** for a transcript. Default: the multilingual `tiny` model with **automatic language detection per clip, restricted to Arabic or English** (Ziad talks in his sleep in both). The detected language is stored per event and shown as an `AR` / `EN` tag; Arabic text is rendered right-to-left. Optional; skipped if not installed.
5. Every event, speech or not, gets a short clip (mp3, or AAC/.m4a) written **before** transcription, so a missing, failing or empty transcription never removes the clip. In the report, tapping a marker on the timeline jumps to the event and plays its clip, and a **Talking only** button filters the list.
6. A self-contained, offline, phone-friendly `index.html` + `summary.json` are written per night; an index page lists all nights.

### 1. Setup (once)

    git clone https://github.com/ziadalwazzan/sleep-audio-processing.git ~/sleep-audio-processing
    cd ~/sleep-audio-processing
    ./setup.sh

- `setup.sh` uses `sudo apt-get` (ffmpeg, python3-venv, build-essential, cmake, git, curl), creates `.venv`, installs numpy and a TFLite runtime,
  downloads the YAMNet model (4 MB) and two quantised whisper models (multilingual tiny + tiny.en, ~32 MB each), then **compiles whisper.cpp** and a small language-detection helper (`bin/whisper-langdet`).
- On a **Pi 3B the whisper.cpp compile takes roughly 20-40 minutes** (single job, to fit in 1 GB RAM). Run it in the background / with `nohup`
  and wait; do not kill it. If you only want sounds without transcripts, run `SKIP_WHISPER=1 ./setup.sh` (about 5 minutes).
- Re-running `./setup.sh` is safe; finished steps are skipped.
- It ends with `./sleep-sounds doctor`. All lines must say `[ok]` except whisper.cpp, which may say `[--]` if you skipped it.
- Set the time zone once so clock times in the report are right: `sudo timedatectl set-timezone Asia/Kuwait` (or pass `--tz Asia/Kuwait` / set `SLEEP_TZ=Asia/Kuwait`).
- **Languages:** by default the multilingual `tiny` model is used and the language is detected **for each clip**. If whisper's best guess is neither Arabic nor English, the helper compares the Arabic and English probabilities and the clip is transcribed again in whichever of the two is higher
  (disable the restriction with `--no-restrict-language` or `SLEEP_WHISPER_RESTRICT=0`; `--language auto --no-restrict-language` gives whisper's unrestricted choice). If the helper is missing, plain auto is used.
- **English-only mode** (as before): `SLEEP_WHISPER_MODEL=tiny.en SLEEP_WHISPER_LANGUAGE=en ./sleep-sounds process FILE`, or `--whisper-model tiny.en --language en`. Force Arabic only: `--language ar`.
- **Optional upgrade:** `base` (multilingual) is more accurate, especially for Arabic, but about twice as slow as `tiny`. Not the default because of the Pi 3B. To use it: `WHISPER_MODELS="tiny tiny.en base" ./setup.sh`, then `SLEEP_WHISPER_MODEL=base ./sleep-sounds process FILE`.

32-bit vs 64-bit Raspberry Pi OS (check with `dpkg --print-architecture`; `armhf` = 32-bit, `arm64` = 64-bit): both are handled by setup.sh.
64-bit installs `ai-edge-litert` (falls back to `tflite-runtime`); 32-bit installs `tflite-runtime` with `numpy<2` (the only TFLite wheels that exist for armv7).
Both need Raspberry Pi OS **Bookworm** (Python 3.11, glibc 2.36) or newer; on older releases see Troubleshooting.

### 2. A new recording arrived: the exact command

The user copies a file (usually `.m4a` from iPhone Voice Memos; anything ffmpeg can read works: m4a, mp3, wav, aac, caf, ogg, opus, flac, mp4/mov) to the Pi. Then run:

    cd ~/sleep-audio-processing
    ./sleep-sounds process "/path/to/the/recording.m4a"

That is all. It prints progress and finishes with `Report: .../data/reports/<night>/index.html`. Notes:

- **Do not run two at once** (a lock makes the second wait). Do not start it while the file is still being copied (check the size stops changing; the `watch` mode does this for you).
- Expect **roughly 15-30 minutes on a Pi 3B** for a normal 8-9 h night (see Runtime). Start it in the background and poll the log:
  `nohup ./sleep-sounds process "/path/rec.m4a" > ~/sleep-run.log 2>&1 &` then `tail -f ~/sleep-run.log`.
- The night folder is named after the recording start (`2026-12-11_2315`), taken from the file's metadata (iPhone files have it), else the file name, else the
  modification time. If the clock times look wrong, re-run with `--start "2026-12-11 23:15"` (local time) and/or `--tz Asia/Kuwait`. Re-running a night overwrites its folder.
- Quick text answer for the chat reply: `./sleep-sounds summary` prints counts, minutes per sound, snoring minutes, what was said and the loudest moments for the newest night.
- Tune sensitivity if needed: `--margin-db 6` (more sensitive, default 8), `--margin-db 12` (only clearly loud sounds), `--min-event 0.5`, `--no-transcribe` (skip speech-to-text, much faster). `./sleep-sounds process --help` lists all.

### 3. Viewing the report

    ./sleep-sounds serve            # prints e.g. http://192.168.1.50:8080/  (same Wi-Fi/LAN as the phone)

Tell the user to open that URL on their phone. It lists every night; tap one for the report (summary, timeline, events with audio players).
Port busy? `--port 8090`. The server has no password: it is for the home network only, do not expose it to the internet.
To serve permanently and auto-process an inbox folder, install the service: `./scripts/install-service.sh` (removes with `--remove`).
The files are plain static HTML in `data/reports/`, so you can also just open `data/reports/<night>/index.html` directly or copy the folder anywhere.

### 4. Automatic mode (optional)

- `./sleep-sounds watch` monitors `data/inbox/`; a file is processed once its size has been unchanged for 30 s (so half-copied files are ignored).
  Finished originals move to `data/processed/`, failures to `data/failed/` (with a `.log`).
- `./sleep-sounds run` = watch + serve in one process (this is what the systemd service runs).
- The user then only needs to drop the file into `~/sleep-audio-processing/data/inbox/` (scp, SMB share, USB stick).

### 5. Where things are

| Path | What |
|---|---|
| `data/reports/index.html` | list of all nights (what `serve` shows first) |
| `data/reports/<night>/index.html` | the report for one night (self-contained, no internet needed) |
| `data/reports/<night>/summary.json` | all numbers + every event (category, confidence, time, duration, transcript, top YAMNet labels) + the loudness curve |
| `data/reports/<night>/clips/NNNN.mp3` | short padded clip for each event |
| `data/inbox/ processed/ failed/` | for `watch` mode |
| `models/`, `bin/whisper-cli`, `bin/whisper-langdet`, `.venv/`, `third_party/` | installed by setup.sh (not in git) |

Override the data location with `SLEEP_DATA_DIR=/mnt/usb/sleep ./sleep-sounds ...` (put it on a USB drive if the SD card is small: ~3 MB of clips per night, plus the recording itself, which is ~250-500 MB).
You can delete the original recording after a successful run if space is tight (the clips and report are self-sufficient).

### 6. Runtime and resources

Measured on an x86 test box (not a Pi), plus conservative estimates for a Pi 3B (Cortex-A53 1.2 GHz, about 8-12x slower per core):

| Step | Measured, 9.3 h file, 1 x86 core | Estimate, Pi 3B |
|---|---|---|
| Pass 1: decode + loudness + events | 32 s | 4-8 min |
| Pass 2: decode again, classify, write clips | 130 s for 1500 events (stress case) | 5 min decode + ~1 s per event: 10-25 min |
| Whisper tiny.en q5_1, per second of speech | ~0.3 s | ~3 s (so 1 min of sleep talk = ~3 min) |
| Whisper tiny (multilingual) with auto language, same clips | ~2x tiny.en (see below) | ~6 s per second of speech |
| **Total, typical night (100-300 events, 1-3 min speech)** | | **about 15-35 min** |

- **tiny vs tiny.en speed:** whisper.cpp runs the encoder twice in auto mode (once to detect the language, once to transcribe). Measured on one x86 core, 11 English clips: tiny.en 15.7 s, multilingual tiny with `-l en` 15.9 s, multilingual tiny with `-l auto` 29.1 s. So the multilingual model itself costs nothing extra; **automatic language detection roughly doubles transcription time**. The Arabic/English restriction only adds work for clips detected as some other language (one detection pass plus one re-transcription). Transcription is usually a small part of a night, so expect a few extra minutes, not double the total.
- A ceiling protects the Pi: at most 600 s of speech clips are transcribed (`--max-transcribe`), at most 1500 events are kept (loudest first).
- **Peak RAM:** the Python process stays at ~60-70 MB; whisper-cli adds ~130 MB while it runs (they do not overlap much). Total stays under ~250 MB. Safe for 1 GB. ffmpeg uses ~30 MB.
- **CPU:** the process lowers its own priority (nice 10, idle I/O class) and uses 2 threads for TFLite and whisper, so the agent keeps running; it will still be busy for the duration.
  Use `nice`-like tuning by editing `tflite_threads` / `whisper_threads` in `sleepsounds/config.py` (set 1 to be even gentler).
- Disk: the whisper.cpp build needs ~1 GB temporarily (the build folder is deleted after install).

### 7. Troubleshooting

- `./sleep-sounds doctor` is the first thing to run. It shows what is missing.
- **"moov atom not found" / "Invalid data"**: the file is incomplete (recording not stopped/saved, or the copy was cut). Re-export and re-copy. Compare sizes on both ends.
- **All events say "Other noise" / warning "YAMNet unavailable"**: no TFLite runtime installed. Try
  `.venv/bin/pip install tflite-runtime "numpy<2"` (or `ai-edge-litert`). On Raspberry Pi OS **Bullseye** or older (glibc < 2.34) pip picks tflite-runtime 2.13 (Python <= 3.10 only);
  if Python is 3.9 that works, otherwise upgrade the OS. Check `.venv/bin/python -c "import platform;print(platform.machine())"`.
- **pip cannot find numpy / wheels on 32-bit**: ensure piwheels is enabled (it is by default on Raspberry Pi OS: `/etc/pip.conf` has `extra-index-url=https://www.piwheels.org/simple`).
- **whisper.cpp build failed or the Pi ran out of memory** while compiling: add temporary swap (`sudo dphys-swapfile swapoff && sudo sed -i 's/^CONF_SWAPSIZE=.*/CONF_SWAPSIZE=1024/' /etc/dphys-swapfile && sudo dphys-swapfile setup && sudo dphys-swapfile swapon`),
  delete `third_party/whisper.cpp/cmake-out` and re-run `./setup.sh`. setup.sh already retries once without CPU auto-detection. Last resort: `SKIP_WHISPER=1 ./setup.sh` and use `--no-transcribe`.
- **Transcripts missing**: `doctor` must show a whisper.cpp binary and model; speech events need the "Talking" label (or a speech score >= 0.3); empty transcript = nothing intelligible (whisper's "[BLANK_AUDIO]" style output is dropped on purpose).
- **Transcript is gibberish / wrong language**: tiny models are small. Check the `AR`/`EN` tag. English only: `--whisper-model tiny.en --language en`. Wrong language on Arabic: try `--language ar`, or the `base` model. Quiet mumbling is hard even for large models; the audio clip is always there to listen to.
- **Too many / too few events**: change `--margin-db` (see above). A fan or AC turning on shows as one long event until the noise floor adapts (~2-3 min).
- **Wrong clock times**: see "A new recording arrived" (`--start`, `--tz`).
- **Phone cannot open the URL**: same network? `hostname -I` for the Pi's IP; try the printed `.local` name; firewall: `sudo ufw allow 8080` if ufw is on.
- **Audio will not play on iPhone**: it needs the Range-capable server (`serve` has it; `python -m http.server` does not).
- Logs of the service: `journalctl -u sleep-sounds -f`. Failed inbox files: `data/failed/*.log`.

### 8. Accuracy: be honest with the user

- Finding sounds is reliable (it is just "louder than the room"). Labelling uses a small general-purpose sound model (YAMNet), so it is good at **snoring, speech, coughs** and weaker at
  laughing, sneezes, breathing and especially movement/rustle, which often end up as "Other noise" or a neighbouring label. Each event shows the top raw YAMNet labels and a confidence (not a calibrated probability), and has a clip to listen to.
- Whisper tiny transcribes clear speech well and mumbling poorly. Treat transcripts as hints. Language detection on clear speech was reliable in the synthetic tests, but mumbled speech can be detected as the wrong language; the clip is always there to listen to.
- The clips matter more than the transcripts: every event has one, and it is kept even if transcription fails.
- Loud snoring can be labelled "Breathing/Gasp" occasionally, and sleep-talking can look like "Other noise" when it is very quiet.
- This is **not a medical device** (no apnea detection or diagnosis).

### 9. Developing / testing (optional)

    .venv/bin/python -m unittest discover -s tests          # fast unit tests, no models needed beyond setup
    sudo apt install espeak-ng
    .venv/bin/python tests/make_test_recording.py data/test/night.m4a --minutes 8      # synthetic night (speech via espeak-ng,
                                                                                         # snore/cough/etc. clips fetched from ESC-50 for local testing only)
    ./sleep-sounds process data/test/night.m4a
    .venv/bin/python tests/evaluate.py data/reports/<night>/summary.json data/test/night.m4a.truth.json

Code map: `sleepsounds/audio.py` (ffmpeg streaming, start time), `detect.py` (levels, floor, events), `classify.py` + `categories.py` (YAMNet + class mapping),
`transcribe.py` (whisper.cpp), `pipeline.py` (orchestration), `report.py` (HTML/JSON), `serve.py`, `watch.py`, `cli.py`, `config.py` (all tunables).

---

## For the human: recording tips

**Recording**
- Plug the phone in and put it on the nightstand, 0.5-1 m from your head, microphone facing you (not buried in a pillow or under the blanket).
- Turn on **Do Not Disturb** (or airplane mode, then re-enable Wi-Fi if you need the connection) so a notification does not ruin the night.
- iPhone: **Voice Memos** is perfect. Start it when you go to bed and stop it when you wake up. Settings > Voice Memos > Audio Quality "Compressed" is fine (smaller files).
  Android: any recorder app that saves m4a/mp3/wav/ogg works.
- Quiet fans and AC are fine; the analyzer measures sounds relative to the room noise.

**Getting the file out of Voice Memos**
- Open the recording > **...** > **Share** > **Save to Files** (choose a folder on the phone) or **AirDrop** it to a Mac.
- Or share straight to the Pi if you have an SSH/SFTP app (Termius, Shellfish).
- Let the recording finish saving (stop it first) before you copy it.

**Copying it to the Pi**
- From a Mac/Linux terminal on the same network (replace the user and host with your Pi's):

      scp "New Recording.m4a" pi@raspberrypi.local:~/sleep-audio-processing/data/inbox/

  (If you use `watch` / the service, that is all. Otherwise send the file anywhere and ask your Pi agent to process it.)
- Windows: `scp` works in PowerShell too, or use WinSCP.
- **SMB share** (drag and drop from Finder/Explorer): on the Pi `sudo apt install samba`, append this to `/etc/samba/smb.conf`, then `sudo smbpasswd -a pi && sudo systemctl restart smbd`:

      [sleep-inbox]
         path = /home/pi/sleep-audio-processing/data/inbox
         writable = yes
         browseable = yes
         valid users = pi

  Connect with Finder > Go > Connect to Server > `smb://raspberrypi.local/sleep-inbox` (Windows: `\\raspberrypi.local\sleep-inbox`).
- A wired connection is faster, but a 250-500 MB file over Wi-Fi takes only a minute or two.

**Morning:** open `http://<pi-ip>:8080/` on your phone (your Pi agent will tell you the exact address), pick the night, and tap the coloured bars on the timeline to jump to a sound and play it.

## Privacy

Recordings and reports stay on your Pi and your home network. The only downloads happen at setup (apt packages, the YAMNet model from Google, whisper models from Hugging Face, whisper.cpp source from GitHub).
The report page has no external requests (no CDN, no fonts, no analytics).

## Credits

[YAMNet](https://github.com/tensorflow/models/tree/master/research/audioset/yamnet) (Apache-2.0, AudioSet classes), [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (MIT) with OpenAI Whisper models (MIT),
[LiteRT / TFLite](https://ai.google.dev/edge/litert) (Apache-2.0), ffmpeg.
