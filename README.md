# NDI-USRV | NDI Signal Generator

A four-channel NDI test signal generator with browser-based management and independent source, resolution, frame-rate and label settings for each channel.

**Current documented release:** `v0.2.2`  
**Tested deployment:** Ubuntu 24.04 LTS, Python 3.12, NDI SDK 6, running as a systemd service.

> Linux is the tested deployment environment. The repository includes a Windows installer and previously documented macOS support, but those installation paths have not been revalidated for v0.2.2.

## Features

| Source | Description |
|---|---|
| **EBU Colorbars** | EBU R 75 colour bars with PLUGE and a 1 kHz test tone. |
| **Broadcast Clock** | Black-background digital clock with a progressive 60-dot seconds ring, 12 inner hour markers, local date and timezone, and a 1 kHz pip each second. |
| **SMPTE LTC** | Biphase-mark LTC audio with a visual timecode display; identical LTC on audio channels 1 and 2 at 48 kHz. |
| **Image** | Upload a JPG or PNG, scale it to the output resolution and repeat it as a static source. |

- Four independent NDI senders.
- Per-channel source, resolution, frame rate, label, enable/disable and restart controls.
- Browser management UI with live FPS, frame count, drop count and channel status over WebSocket.
- NDI SDK loaded through Python `ctypes`, without `ndi-python` or compiling a Python binding.
- CPU-based frame generation. **NVIDIA GPU/CUDA acceleration is not required or offered in the web UI.**
- MOCK mode for development without the NDI SDK (no real NDI transmission).

## Requirements

### Required for real NDI output

- Python **3.10 or newer** and the packages in `requirements.txt` (Python 3.12 used on the tested Ubuntu host).
- **NDI SDK 6**, with its shared runtime library accessible to the process (for example, `libndi.so.6` on Linux). Obtain the SDK from the [official NDI SDK download page](https://ndi.video/for-developers/ndi-sdk/download/).
- Network connectivity suitable for NDI discovery and streaming.

### Recommended for the broadcast clock

- **DSEG7 Classic** for the digital hours, seconds and date. On Ubuntu/Debian:

    sudo apt update
    sudo apt install fonts-dseg

  The clock falls back to DejaVu fonts when the DSEG7 font files cannot be loaded. If the display does not use DSEG7, check the installed font paths against those in `generators/clock.py`.

### Not required for the current generators

- NVIDIA GPU, CUDA or CuPy.
- FFmpeg.
- Docker.
- NDI Tools on the transmitting server.

## Quick start (Ubuntu/Linux)

1. Install Python and the recommended font package:

    sudo apt update
    sudo apt install python3 python3-venv python3-pip fonts-dseg

2. Download and install **NDI SDK 6** following the vendor's instructions. Ensure the NDI shared library can be found by the dynamic loader.
3. Clone the repository and enter its directory:

    git clone https://github.com/jmggs/NDI-USRV.git
    cd NDI-USRV

4. Review `install.sh` and run it if its paths and service configuration fit your host:

    sudo bash install.sh

5. Check the installed service and open the UI on the port configured for that installation:

    systemctl status ndi-generator.service

The application CLI has historically defaulted to **port 8080**; the tested `hlsserver` deployment uses **port 8081** through its service arguments. Do not assume the port is the same on every installation.

### Manual/development launch

Install the Python dependencies into a virtual environment and run the application directly:

    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    .venv/bin/python main.py --host 0.0.0.0 --port 8080

For a development run **without** NDI transmission:

    NDI_MOCK=1 .venv/bin/python main.py --mock-ndi --port 8080

The mock mode is intended for testing the application logic; it does not publish real NDI sources.

### Windows / macOS

The repository includes `install.ps1` for Windows and has previously documented macOS installation support. These installation flows have **not been confirmed against v0.2.2**. Verify NDI SDK library paths, Python dependencies and service integration before production use.

## Command-line and configuration

The application includes options for host, port, mock NDI mode and log level. Some builds also retain the legacy `--gpu` flag for compatibility; this is **not evidence of active GPU acceleration**. Use `python main.py --help` on the installed version for the definitive CLI list.

Typical options:

    python main.py --host 0.0.0.0 --port 8080
    python main.py --mock-ndi --port 8080

Configuration is stored in `channels.json` by the channel manager. Existing `use_gpu` fields may remain in older configurations for compatibility but are not selectable in the v0.2.2 web UI.

## API reference

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/channels` | Channel configuration and live status |
| `GET` | `/api/channels/{id}` | Individual channel |
| `PATCH` | `/api/channels/{id}` | Update selected channel fields |
| `POST` | `/api/channels/{id}/restart` | Restart a channel |
| `POST` | `/api/channels/{id}/upload` | Upload a source image |
| `GET` | `/api/options` | Sources, resolutions and frame rates |
| `GET` | `/api/system` | System information (legacy GPU detection may still be exposed) |
| WebSocket | `/ws` | Live channel statistics |

Example PATCH body:

    {
      "source": "colorbars",
      "resolution": "1080p",
      "fps": "25",
      "enabled": true,
      "label": "STUDIO A"
    }

The channel identifiers used by the UI are zero-based (`0` to `3`).

## Video formats

The UI provides the resolution and frame-rate options reported by `/api/options`. The previously documented options are:

| Resolution key | Dimensions |
|---|---|
| `480p` | 720 x 480 |
| `576p` | 720 x 576 |
| `720p` | 1280 x 720 |
| `1080p` | 1920 x 1080 |
| `1080i` | 1920 x 1080 (interlaced option) |
| `UHD` | 3840 x 2160 |
| `4K` | 4096 x 2160 |

Previously documented frame rates: **23.98, 24, 25, 29.97, 30, 50, 59.94 and 60 fps**. Actual availability is determined by the running application and source-specific constraints.

## LTC technical notes

- SMPTE 12M / ST 12-1-style 80-bit LTC words encoded as biphase-mark audio.
- 48 kHz, stereo, float32 planar output.
- **Channel 1: LTC; Channel 2: identical LTC** (no separate pilot tone).
- LTC audio level is configured at approximately **-18 dBFS** in the generator.
- The current generator is **non-drop-frame**; `drop_frame=True` is rejected.
- The implementation includes nominal 24/25/30/50/60 fps handling and fractional-rate sample-count management. Higher-rate frame-pair behaviour and all rate combinations should be verified with the intended receiving equipment.
- **Practical reception was confirmed by the project operator on a TriCaster TC1 and Softron MovieRecorder.** This is not a blanket certification for every device or frame rate.

## Broadcast clock technical notes

- Black background with 60 outer dots progressively turning red during each minute.
- Twelve subtle inner hour markers.
- Local server time, date in `DD.MM.YYYY`-style formatting and timezone label.
- DSEG7 Classic preferred for digital numerals; DejaVu fallback.
- 1 kHz pip at approximately -18 dBFS, generated in stereo float32 planar audio.
- BGRA video frames, with resolution and frame rate selected through the UI.

## Project structure

    NDI-USRV/
    |-- main.py                 Application entry point
    |-- ndi_wrapper.py          NDI SDK ctypes wrapper and MOCK fallback
    |-- channel_manager.py      Channel lifecycle and saved configuration
    |-- web_server.py           REST API, WebSocket and web UI hosting
    |-- generators/
    |   |-- colorbars.py
    |   |-- clock.py
    |   |-- ltc.py
    |   `-- image_src.py
    |-- static/
    |   `-- index.html
    |-- channels.json           Saved channel configuration
    |-- uploads/                Uploaded source images
    |-- requirements.txt
    |-- install.sh
    |-- install.ps1
    `-- ndi-generator.service

## Operational notes

- Keep the NDI SDK installed and available to the service account; otherwise the wrapper may fall back to MOCK mode.
- Check `systemctl status ndi-generator.service` and the service journal when troubleshooting on Linux.
- Use a maintenance window for service restarts because all active NDI feeds can be interrupted.
- For long-running operation, monitor process RSS, CPU utilisation, channel FPS and dropped frames.

## License and trademarks

The repository README previously identified the project license as **MIT**. Verify that the repository contains the corresponding license text before redistributing. The NDI SDK is separately licensed by its vendor; installing or distributing it is subject to the vendor's terms. NDI is a trademark of its respective owner.
