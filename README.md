# Apartment Wi-Fi map

An interactive 3D map of Wi-Fi around an apartment, measured by walking through it with a phone.

**Open it:** https://leop89.github.io/wifi-map/

Drag to rotate, scroll or pinch to zoom, and press **Replay walk** to watch the map fill in.

## What it measures

- **Connection quality:** how steadily the phone's position updates (30 a second) reach the PC. Long gaps show as red.
- **Signal strength:** the level the iPhone itself reports, in dBm, sent by an Apple Shortcut. Appears once a walk has recorded it.

## What's here

| File | Purpose |
|---|---|
| `index.html` | The web page, with the readings built in |
| `data/` | Raw readings: position in metres and the measured value |
| `blender/apartment_wifi_map.py` | Blender 5 add-on that records a walk and colours the floor live |

The add-on receives position from an iPhone app that sends FreeD tracking data. Signal strength comes from an Apple Shortcut that sends each reading to the PC.
