"""Writes layout.json from the add-on, so the page and Blender always share one floor plan. Needs: pip install bpy numpy"""
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent / "blender"))
import apartment_wifi_map as m
rd = lambda q: [round(v, 3) for v in q]
layout = dict(size=m.SIZE, walls=[rd(w) for w in m.WALLS], rooms=[rd(w) for w in m.ROOMS], names=m.ROOM_NAMES,
              windows=[rd((a + m.OX, b + m.OY, c + m.OX, d + m.OY)) for a, b, c, d in m._WINDOWS],
              fixed=[[f[0], *rd(f[1:])] for f in m.FURNITURE if f[0] in m.FIXED], gateway=rd(m.ROUTER[:2]))
(here / "layout.json").write_text(json.dumps(layout, separators=(",", ":")))
