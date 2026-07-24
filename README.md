# CS2Bot

Experimental computer-vision and input-automation project for Counter-Strike 2.
It combines screen capture, YOLO detection, Game State Integration (GSI),
recoil patterns, and optional map navigation.

## Requirements

- Python 3.9 or newer
- Counter-Strike 2 and Steam
- A supported Linux or Windows input/capture backend
- NVIDIA GPU and CUDA are recommended for real-time inference

Install the Python packages in a virtual environment:

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

On Linux, run the diagnostic helper after activating the same environment:

```bash
python check_linux.py
```

## Setup

1. Copy `gsi/gamestate_integration_cs2bot.cfg` to:
   `.../game/csgo/cfg/gamestate_integration_cs2bot.cfg`.
2. In CS2, set:

   ```text
   cl_radar_rotate 0
   cl_radar_always_centered 0
   cl_radar_square_always 1
   ```

3. Configure the game path, model, capture backend, and platform profile in
   the GUI or in `config.py`.
4. Run sensitivity calibration when needed:

   ```bash
   python tools/calibrate_x360.py
   ```
5. set sensitivity на 0.4 на кожному акаунті
## Run

The GUI is the recommended launcher:

```bash
python gui.py
```

For a direct launch:

```bash
python main.py
```

Configuration selected in the GUI is stored locally in `gui_config.json`.

## Default hotkeys

| Key | Action |
| --- | --- |
| Caps Lock | Toggle aim/shoot |
| `\\` | Toggle map movement |
| Ctrl+T | Switch team |
| Ctrl+G | Cycle recoil weapon |
| Ctrl+Q | Stop the bot |

Other hotkeys are defined in `HotkeyConfig` in `config.py`.

## Project map

- `vision/` — YOLO detector, model utilities, and training/export tools
- `grabbers/` — screen/window capture backends
- `controls/` — keyboard, mouse, and global hotkey backends
- `aiming/` — target selection, FOV movement, recoil, minimap logic
- `movement/` — maps, navmeshes, missions, and navigation
- `gsi/` — CS2 Game State Integration server and config
- `tools/` — calibration, model export, and navigation utilities

## Notes

Windows support exists but should be treated as experimental until tested on
the target system. Maps without calibration/navdata cannot use automatic
navigation. See `TASKS.md` for the current backlog and detailed development
notes.
