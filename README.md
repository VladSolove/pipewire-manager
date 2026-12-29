# PipeWire Manager

**PipeWire Manager** is a lightweight GTK3 utility for managing PipeWire virtual audio devices, filter chains, routing, and presets. It is designed to be simple, keyboard- and screen-reader-friendly (Orca), and safe for your system audio stack—avoiding broken static configs in PipeWire/WirePlumber directories.

## Key Features

* **Overview Tab**
  * Three clean tables: **Outputs, buses & effects**, **Microphones & inputs**, and **Active applications**.
  * Live volume and Mute controls tied to the currently selected row.
  * Active applications are grouped by name to avoid duplicate stream entries.
  * Displays incoming and outgoing node links (`←` / `→`) with tooltips for long link chains.
* **Devices Tab**
  * Create, edit, start/stop, and delete virtual audio buses (`null-sink`) and filter chains (`libpipewire-module-filter-chain`).
  * Built-in effects: **5-band parametric EQ**, **Delay**, **WAV IR Convolver**, and **7.1 SOFA Spatializer** (with live angle and per-channel gain tuning).
  * Optional LADSPA plugins (shown automatically only if found locally in `./` / `./plugins/` or in `/usr/lib/ladspa/` / `/usr/local/lib/ladspa/`): **RNNoise** (noise suppressor), **SC4 Compressor**, and **Fast Lookahead Limiter**.
  * Real-time parameter updates via `pw-cli set-param` without restarting the filter.
* **Routes Tab**
  * Unified `Source → Destination` routing table.
  * Routes applications via `pactl move-sink-input` and optional WirePlumber rules (`51-pwm-*.conf`).
  * Routes microphones, buses, and effects via `pw-link` using numeric port IDs to handle duplicate node names reliably.
* **Presets Tab**
  * Save and restore complete snapshots (virtual devices, effect parameters, routes, and optionally volumes/Mute) in `~/.config/pipewire-manager/presets/`.
  * Set a single **default preset** to be applied on login via a safe user systemd unit (`pipewire-manager-autostart.service`) that runs after PipeWire and WirePlumber start.
* **Localization (EN / RU)**
  * Automatic system language detection on startup.
  * Right-click (or press `Menu` / `Shift+F10`) anywhere in the window to switch between **English** and **Русский**. The choice is saved in `~/.config/pipewire-manager/state.json`.

## Dependencies

* Python 3 with PyGObject (`python-gobject`) and GTK 3
* PipeWire, WirePlumber, and `pipewire-pulse`
* CLI tools: `pw-dump`, `pw-link`, `pw-cli`, `pactl`, `systemctl`
* *(Optional)* LADSPA plugins for extra effects:
  * `librnnoise_ladspa.so` (RNNoise)
  * `sc4_1882.so` and `fast_lookahead_limiter_1913.so` (`swh-plugins`)

## How to Run

1. Make sure all project files (`pipewire-manager.py`, `core.py`, `ui.py`, `i18n.py`) are in the same directory.
2. Launch the GUI:
   ```bash
   python3 pipewire-manager.py
