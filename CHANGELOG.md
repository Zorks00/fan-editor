# Changelog

All notable changes to Fan Editor. Versions follow [semantic versioning](https://semver.org).

## Unreleased (0.1.0)

First public beta.

### Added
- Fan curves for the CPU and GPU fans, with a Quieter ↔ Cooler slider or point-by-point editing.
- CPU power limits, GPU Dynamic Boost and GPU temperature target, checked against the laptop.
- Profiles (Silent, Balanced, Gaming and your own), switched by click, Fn+F5 or the charger.
- Battery charge limit.
- Graphics mode: Eco, Standard and Ultimate on laptops whose firmware allows it.
- Screen refresh rate: 60 Hz on battery, full rate on the charger (GNOME, KDE, X11).
- Screen overdrive per profile (on for Gaming, off for Silent and Balanced).
- Keyboard lighting: colour wheel, effects, brightness.
- Safety watchdog: the firmware takes the fans back when it gets too hot.
- Compact main window plus Advanced settings, tray icon and notifications.
- `fanedit` terminal command with tab-completion, `fanedit guide` and `man fanedit`.
- Stop and Restore asusd, which otherwise undoes Fan Editor's settings.
- Update check with one-click install, and the Key Editor extra.
- One-command install for any distribution.
