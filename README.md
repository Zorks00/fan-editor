<p align="center">
  <img src="assets/readme/hero.svg" width="100%" alt="Fan Editor: fan curves, power limits, battery limit and keyboard lighting for ASUS TUF laptops on Linux">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/main-dark.png">
    <img src="docs/screenshots/main.png" width="320" alt="Fan Editor's main window: CPU and GPU temperatures, mode, battery limit and keyboard">
  </picture>
</p>

## Download

1. Download **[fan-editor.tar.gz](https://github.com/Zorks00/fan-editor/releases/latest/download/fan-editor.tar.gz)**
2. Extract it (right-click → **Extract Here**)
3. Open a terminal in the extracted folder and run:

   ```bash
   sudo ./scripts/install.sh
   ```

Then open **Fan Editor** from your app menu. It updates itself when a new version is out.

To remove it: `sudo /opt/fan-editor/uninstall.sh`

## What it does

- **Fans:** quieter or cooler with one slider, or draw your own curve
- **Modes:** Silent, Balanced and Gaming, switched with **Fn+F5** or the charger
- **Power:** CPU and GPU power limits
- **Battery:** stop charging at 80% so the battery lasts longer
- **Screen:** 60 Hz on battery, overdrive for games
- **Keyboard:** colours, effects and brightness
- **Terminal:** everything also works with `fanedit` (try `fanedit guide`)

## Supported laptops

Tested on **ASUS TUF** laptops. Other TUF and ROG laptops should work.

---

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changes](CHANGELOG.md) ·
GPL-3.0-or-later · Not affiliated with ASUS
