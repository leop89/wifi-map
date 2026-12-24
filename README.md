# Apartment Wi-Fi map

An interactive 3D map of Wi-Fi around an apartment, measured by walking through it with a phone.

**Open it:** https://leop89.github.io/wifi-map/

Drag to rotate, scroll or pinch to zoom, and press **Replay walk** to watch the map fill in. Use **Results** to switch between earlier walks, or see them all combined.

## Live walks and privacy

The page shows saved walks to everyone. Live walks are private: they show only to people with the private link.

- **Encrypted end to end.** Blender encrypts each update (AES-256, signed with HMAC-SHA-256) before it leaves the PC. The public relay that passes it on (broker.emqx.io) sees only scrambled data. It can still tell when something is being sent, roughly how much, and from which internet address.
- **The key is only in the link and on the devices that opened it.** Browsers never send the part after `#` to a server. In Blender, **Copy private link** copies it, and the button beside it makes a new link and turns off the old one. On Windows the key is stored under the account's own data protection. Never put the link in this repository.
- **Delivery is confirmed.** The relay runs several servers that don't always share messages, so Blender sends to each one and shows "live" only once they confirm.
- **Fakes are ignored.** The page drops anything unsigned, changed, repeated or old, and asks before a different link replaces the saved one.
- **Limits.** Anyone holding the link can watch, could read earlier live data if they had recorded it, and could send fake data. Whoever controls this GitHub account controls the page, so protect it with two-factor sign-in.
- **No ads, trackers or cookies.** The page may run only its own code and contact only GitHub, plus the relay when live view is on. Browsers refuse everything else.
- **On the home network,** the add-on accepts readings only from local addresses and, while it is tracking a phone, only from that phone.

Saved walks are public, including their times and the floor plan.

## What it measures

- **Connection quality:** how steadily the phone's position updates (30 a second) reach the PC. Long gaps show as red.
- **Signal strength:** the level the iPhone itself reports, in dBm, sent by an Apple Shortcut.

## What's here

| Path | Purpose |
|---|---|
| `index.html` | The web page, built from the files below. Don't edit it by hand |
| `data/` | One file per walk: position in metres and the measured value |
| `page/` | Page template, floor plan and the build script |
| `blender/apartment_wifi_map.py` | Blender 5 add-on that records a walk and colours the floor live |
| `lib/` | The two libraries the page uses, unmodified: three.js 0.188.0 and MQTT.js 5.18.1 |
| `tests/` | Checks for the add-on and the page |

The add-on receives position from an iPhone app that sends FreeD tracking data. Signal strength comes from an Apple Shortcut that sends each reading to the PC.

Phone tracking drifts, so the add-on turns and shifts each path slightly until it stays inside the rooms and goes through doorways. Measured values are never changed.

## Add a walk

Upload the `wifi_walk_*.csv` that Blender saved to the `data` folder ([upload page](https://github.com/leop89/wifi-map/upload/main/data)) and press **Commit changes**. The page finds it by itself after a minute or two.

To build it into the page as well, run `python page/build.py`, then commit and push. If the floor plan in the add-on changes, run `python page/layout.py` first.

## Tests

```
python tests/test_addon.py                 # needs: pip install bpy numpy cryptography
cd tests && npm install && python test_page.py   # needs: pip install playwright bpy numpy && playwright install chromium
```
