# Apartment Wi-Fi map

An interactive 3D map of Wi-Fi around an apartment, measured by walking through it with a phone.

**Open it:** https://leop89.github.io/wifi-map/

Drag to rotate, scroll or pinch to zoom, and press **Replay walk** to watch the map fill in. Use **Results** to switch between earlier walks, or see them all combined.

## Live walks

The page updates by itself while someone is walking; leave it open. Blender sends the walk so far about once a second through a free public message relay (broker.emqx.io, encrypted in transit), because GitHub Pages can only host files. Anyone with the page can see a live walk, and nothing is kept on the relay. Untick **Show live on web page** in the add-on to walk privately. The relay is open to anyone, so the page treats live data as display only and never saves it.

## What it measures

- **Connection quality:** how steadily the phone's position updates (30 a second) reach the PC. Long gaps show as red.
- **Signal strength:** the level the iPhone itself reports, in dBm, sent by an Apple Shortcut.

## What's here

| File | Purpose |
|---|---|
| `index.html` | The web page, with the readings built in |
| `data/` | Raw readings: position in metres and the measured value |
| `blender/apartment_wifi_map.py` | Blender 5 add-on that records a walk and colours the floor live |

The add-on receives position from an iPhone app that sends FreeD tracking data. Signal strength comes from an Apple Shortcut that sends each reading to the PC.
