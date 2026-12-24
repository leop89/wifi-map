bl_info = {
    "name": "Apartment WiFi Map",
    "author": "Built with Claude",
    "version": (1, 4, 1),
    "blender": (5, 0, 0),
    "location": "3D View > Sidebar (N) > WiFi Map",
    "description": "Live Wi-Fi heat map from iPhone position and signal strength",
    "category": "3D View",
}

import base64
import collections
import csv
import ctypes
import hashlib
import hmac
import http.server
import ipaddress
import json
import math
import os
import random
import re
import secrets
import socket
import ssl
import threading
import time
import traceback
import urllib.parse

import bpy
import numpy as np

try:
    import winsound
except ImportError:      # not on Windows
    winsound = None
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty,
                       PointerProperty, StringProperty)
from mathutils import Vector

COLL = "Apartment"
STRONG, WEAK = -35.0, -80.0      # dBm at the green and red ends of the scale
CELL = 0.15                      # heat map cell size, metres
REACH = 0.7                      # how far one reading spreads, metres
RELAY = ("broker.emqx.io", 8883)  # free public relay. It only ever sees encrypted data
PAGE = "https://leop89.github.io/wifi-map/"
STALE = 3.0                      # ignore position/signal older than this, seconds

# ---------------------------------------------------------------- layout
# Traced from the phone scan of 12/22/2026, in metres, using the scan's own coordinates.
# Expect errors of a few centimetres. Positive y points toward the front door.
OX, OY = 3.76, 5.12              # shift that puts the apartment's corner at 0, 0
SIZE = (7.6, 10.1)
_WALLS = [  # x1, y1, x2, y2, thickness; gaps are doorways
    (-3.76, -5.12, 1.09, -5.12, .12),                                   # kitchen and bedroom, window end
    (-3.76, -5.12, -3.76, -.5, .12), (-3.76, -.5, -3.16, -.5, .12),     # kitchen, cabinet side
    (-3.16, -.5, -3.16, 4.78, .12),                                     # hall, closet side
    (-3.16, 4.78, -2.95, 4.78, .12), (-2.03, 4.78, -1.8, 4.78, .12),    # either side of front door
    (-1.8, 3.58, -1.8, 4.9, .16), (-2.0, .63, -2.0, 2.3, .14),          # either side of living room opening
    (-1.8, 4.9, 3.73, 4.9, .12), (3.73, 1.2, 3.73, 4.9, .12),           # living room, desk and TV walls
    (-2.0, 1.25, 3.73, 1.2, .12),                                       # living room, window wall
    (-2.0, .63, -1.13, .63, .12), (-1.13, .5, -1.13, 1.2, .12), (-1.13, -.31, -1.13, -.15, .12),
    (1.12, -.31, 1.12, 1.2, .12), (-1.2, -.31, 1.12, -.31, .2),         # bathroom
    (1.09, -5.12, 1.09, -.31, .12), (-2.07, -5.12, -2.07, -.35, .16),   # bedroom
]
WALLS = [(a + OX, b + OY, c + OX, d + OY, t) for a, b, c, d, t in _WALLS]
_ROOMS = [  # floor areas: x1, y1, x2, y2
    (-3.7, -5.06, -2.15, -.5), (-3.1, -.5, -1.13, .57), (-3.1, .57, -2.0, 4.72), (-2.1, 2.3, -1.7, 3.58),
    (-1.8, 1.26, 3.67, 4.84), (-1.95, .69, -1.19, 1.19), (-1.13, -.21, 1.06, 1.14), (-2.0, -5.06, 1.03, -.35)]
ROOMS = [(a + OX, b + OY, c + OX, d + OY) for a, b, c, d in _ROOMS]
ROOM_NAMES = ["Kitchen", "Hall", "Hall", "Hall", "Living room", "Closet", "Bathroom", "Bedroom"]    # same order
_WINDOWS = [(1.03, -2.2, 1.03, -1.0), (1.03, -4.5, 1.03, -3.4), (-1.1, -5.06, .1, -5.06), (1.6, 1.27, 3.1, 1.27)]
_FURNITURE = [  # name, x, y, width, depth, height, height off floor (x, y = centre)
    ("Bed (queen)", .2, -1.48, 1.52, 2.03, .6, 0), ("Nightstand", -.87, -.62, .45, .4, .55, 0),
    ("Bedroom desk", -1.7, -2.9, .52, 1.1, .75, 0), ("Bedroom chair", -1.1, -3.2, .5, .5, .85, 0),
    ("Wardrobe", .6, -4.8, .75, .45, 1.8, 0),
    ("TV", 3.6, 2.96, .08, 1.7, .95, .95), ("TV stand", 3.42, 2.9, .4, 1.6, .5, 0),
    ("Living desk", -.85, 4.5, 1.6, .65, .75, 0), ("Couch (check)", 1.25, 4.35, 1.9, .85, .8, 0),
    ("Tree", 3.2, 1.6, .7, .7, 1.6, 0), ("Long cabinet", .8, 1.48, 1.4, .4, .8, 0),
    ("Side table", -1.3, 1.75, 1.1, .7, .75, 0), ("Hall bench", -2.93, 3.1, .3, .7, .5, 0),
    ("Kitchen counter", -3.37, -2.2, .65, 3.3, .9, 0), ("Bathtub", .7, .46, .68, 1.3, .5, 0),
]
FURNITURE = [(n, x + OX, y + OY, *r) for n, x, y, *r in _FURNITURE]
FIXED = {"Kitchen counter", "Bathtub"}


def _pt(x, y):
    return x + OX, y + OY


ROUTER = (*_pt(3.5, 2.03), 0.0)  # beside the TV, window side
START, HALL_END = _pt(-2.55, 4.11), _pt(-2.55, -4.45)   # 2 ft inside the front door; far end of the kitchen
SIM_PATH = [_pt(*p) for p in (
    (-2.5, 4.2), (-2.5, 2.95), (-1, 2.95), (-.6, 3.7), (.5, 2.9), (2.8, 3.6), (2.9, 2.2), (.6, 2.2), (-1, 2.6), (-1, 2.95),
    (-2.5, 2.95), (-2.5, .15), (-1.6, .15), (.1, .15), (-1.6, .15), (-1.6, -.9), (-1.1, -2.2), (-1, -4.4), (.4, -4.0),
    (-1, -4.0), (-1.6, -.9), (-1.6, .15), (-2.6, .15), (-2.6, -4.7))]


def beep(*tones):
    """Play (pitch, milliseconds) tones without holding Blender up."""
    if winsound:
        threading.Thread(target=lambda: [winsound.Beep(f, ms) for f, ms in tones], daemon=True).start()


# ---------------------------------------------------------------- live data
class Live:
    """Shared by the network threads and Blender's main thread. No bpy use here."""

    def __init__(self):
        self.lock = threading.Lock()
        self.run_id = 0
        self.running = False
        self.raw = None          # (x, y, z, time) from the tracker, metres
        self.phone_ip = ""
        self.signal = None       # (dBm, band, time)
        self.pos_status = self.sig_status = ""
        self.samples = []        # (x, y, dBm)
        self.sim_start = 0.0
        self.session = 0         # goes up each time the phone starts afresh
        self.handled = 0         # last session the main thread has set up
        self.live_since = 0.0    # when this session's camera tracking began
        self.origin = None       # phone position at the front door
        self.far = 0.0           # farthest point reached on the first straight walk
        self.hall = self.side = None     # directions in the phone's own coordinates
        self.side_reach = 0.0
        self.settled = False
        self.current = []        # this session: (raw x, y, z, dBm), placed on the map when drawn
        self.fix = (0.0, 0.0, 0.0)       # small turn (degrees) and shift (m) that fits this session to the walls
        self.fixed_at = 0        # readings in the session when it was last fitted
        self.fitting = False
        self.fit_id = 0
        self.last_seen = 0.0
        self.arrivals = collections.deque(maxlen=400)   # when each position packet came in
        self.source = ""         # real or simulated readings
        self.latest = {}         # last value of each kind
        self.saved = True        # nothing new since the final save
        self.save_at, self.save_count = 0.0, 0
        self.started = ""
        self.last_draw = 0.0
        self.base = 0            # where this walk starts in samples
        self.web = None          # Broadcast while sharing
        self.web_note = ""       # why nothing is being shared
        self.web_at = self.web_full = 0.0


live = Live()


def parse_freed(data):
    """FreeD type D1 packet -> (x, y, z) in metres, or None."""
    if len(data) != 29 or data[0] != 0xD1 or (0x40 - sum(data[:28])) & 0xFF != data[28]:
        return None
    return tuple(int.from_bytes(data[i:i + 3], "big", signed=True) / 64000.0
                 for i in (11, 14, 17))


def link_quality(now, window=1.5):
    """0-100: how steadily the phone's 30 packets a second got here. None until there is enough data."""
    with live.lock:
        times = [t for t in live.arrivals if t > now - window - 1.0]
    if len(times) < 5:
        return None
    # A gap counts if it ended inside the window, so a dropout marks the place where it happened.
    gaps = [b - a for a, b in zip(times, times[1:]) if b > now - window]
    worst = max(gaps + [now - times[-1]])
    # 60 ms or less is perfect, a full second of silence is zero.
    return 100 * max(0.0, min(1.0, 1 - math.log(max(worst, 0.06) / 0.06) / math.log(1 / 0.06)))


def from_phone(address):
    """Only devices at home may send readings and, while a phone is being tracked, only that phone."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if not ip.is_private:
        return False
    raw = live.raw
    return not (live.phone_ip and raw and time.time() - raw[3] < 10) or address == live.phone_ip


def position_worker(run_id, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for attempt in range(20):    # a previous run may need a moment to let go of the port
        try:
            sock.bind(("0.0.0.0", port))
            break
        except OSError as err:
            if attempt == 19 or live.run_id != run_id:
                live.pos_status = f"Port {port} unavailable: {err}"
                sock.close()
                return
            time.sleep(0.1)
    sock.settimeout(0.5)
    live.pos_status = "Waiting for phone..."
    bad = 0
    with sock:
        while live.running and live.run_id == run_id:
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                if live.raw and time.time() - live.raw[3] > STALE:
                    live.pos_status = "Phone stopped sending"
                continue
            except OSError:
                continue
            if not from_phone(addr[0]):
                continue
            p = parse_freed(data)
            if p is None:
                bad += 1
                if bad > 10:
                    live.pos_status = "Data arriving, but it is not FreeD"
                continue
            if live.run_id != run_id:
                break
            now, last = time.time(), live.raw
            if last is None:
                fresh = True
            else:
                gap, jump = now - last[3], math.dist(p, last[:3])
                home = math.hypot(*p) < 0.3
                # Weak Wi-Fi also causes gaps, so a gap alone does not count as a new start.
                fresh = (home and (jump > 1.0 or gap > 5)) or jump > 1.0 + 2.5 * gap
            with live.lock:
                live.raw = (*p, now)
                if fresh:
                    live.arrivals.clear()
                    live.session += 1
                    live.live_since = 0.0
                live.arrivals.append(now)
                if not live.live_since and any(p):
                    live.live_since = now
                live.phone_ip = addr[0]
            live.pos_status = f"Tracking {addr[0]}"


def parse_rssi(path):
    """'/-58' or '/?rssi=-58' -> -58.0. Anything else -> None."""
    found = re.fullmatch(r"/(?:\?rssi=)?(-\d{1,3})(?:\.\d+)?", urllib.parse.unquote(path).strip())
    value = float(found.group(1)) if found else 0.0
    return value if -100 <= value <= -10 else None


class SignalHandler(http.server.BaseHTTPRequestHandler):
    """Receives the iPhone's own signal reading from a Shortcut."""
    timeout = 5
    server_version, sys_version = "WiFiMap", ""      # don't tell strangers what runs here

    def do_GET(self):
        value = parse_rssi(self.path)
        if value is not None:
            with live.lock:
                live.signal = (value, "phone", time.time())
            live.sig_status = "Receiving from iPhone"
        elif self.path != "/favicon.ico":
            live.sig_status = "Shortcut sent no signal value"
        body = b"OK" if value is not None else b"Send a signal value, for example /-58"
        self.send_response(200 if value is not None else 400)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class SignalServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False     # on Windows, reuse would let two programs share the port

    def verify_request(self, request, client_address):
        return from_phone(client_address[0])


def signal_worker(run_id, port):
    for attempt in range(20):       # a previous run may need a moment to let go of the port
        try:
            server = SignalServer(("0.0.0.0", port), SignalHandler)
            break
        except OSError as err:
            if attempt == 19 or live.run_id != run_id:
                live.sig_status = f"Port {port} unavailable: {err}"
                return
            time.sleep(0.1)
    server.timeout = 0.3
    live.sig_status = "Waiting for Shortcut"
    with server:
        while live.running and live.run_id == run_id:
            server.handle_request()


# ---------------------------------------------------------------- simulation
def sim_position(t, speed=0.8):
    legs = [(a, b, math.dist(a, b)) for a, b in zip(SIM_PATH, SIM_PATH[1:])]
    d = t * speed
    for a, b, length in legs:
        if d <= length:
            f = d / length
            return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, False
        d -= length
    return (*SIM_PATH[-1], True)


def crosses(p, q, w):
    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    a, b = w[:2], w[2:4]
    return side(p, q, a) * side(p, q, b) < 0 and side(a, b, p) * side(a, b, q) < 0


def sim_signal(x, y, router):
    d = max(0.5, math.dist((x, y), router))
    walls = sum(crosses((x, y), router, w) for w in WALLS)
    return -38 - 22 * math.log10(d) - 6 * walls + random.gauss(0, 1.2)


# ---------------------------------------------------------------- scene
def colour(value, kind):
    low, high = (0.0, 100.0) if kind == "QUALITY" else (WEAK, STRONG)
    t = max(0.0, min(1.0, (value - low) / (high - low)))
    stops = [(0.70, 0.03, 0.03), (0.95, 0.35, 0.02), (0.90, 0.80, 0.05), (0.05, 0.55, 0.12)]
    i = min(2, int(t * 3))
    f = t * 3 - i
    return tuple(a + (b - a) * f for a, b in zip(stops[i], stops[i + 1])) + (1.0,)


def material():
    mat = bpy.data.materials.get("WiFi Map colours")
    if mat is None:
        mat = bpy.data.materials.new("WiFi Map colours")
        mat.use_nodes = True
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        attr = nodes.new("ShaderNodeVertexColor")
        attr.layer_name = "Col"
        bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
        links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def add_mesh(name, verts, faces, rgb, coll, loc=(0, 0, 0)):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    col = me.color_attributes.new("Col", "FLOAT_COLOR", "POINT")
    col.data.foreach_set("color", [*rgb, 1.0] * len(verts))
    me.color_attributes.active_color = col
    me.materials.append(material())
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    coll.objects.link(ob)
    return ob


def add_box(name, x, y, z, w, d, h, rgb, coll):
    """Box whose origin sits at the centre of its base."""
    a, b = w / 2, d / 2
    v = [(sx * a, sy * b, sz) for sz in (0, h) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    f = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return add_mesh(name, v, f, rgb, coll, (x, y, z))


def build(context):
    old = bpy.data.collections.get(COLL)
    if old:
        for ob in list(old.objects):
            bpy.data.objects.remove(ob, do_unlink=True)
        bpy.data.collections.remove(old)
    coll = bpy.data.collections.new(COLL)
    context.scene.collection.children.link(coll)

    nx, ny = math.ceil(SIZE[0] / CELL), math.ceil(SIZE[1] / CELL)
    verts = [(i * CELL, j * CELL, 0) for j in range(ny + 1) for i in range(nx + 1)]
    faces = [(j * (nx + 1) + i, j * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i)
             for j in range(ny) for i in range(nx)
             if any(a <= (i + .5) * CELL <= c and b <= (j + .5) * CELL <= d for a, b, c, d in ROOMS)]
    add_mesh("Heat floor", verts, faces, (0.35, 0.35, 0.37), coll).hide_select = True

    for n, (x1, y1, x2, y2, t) in enumerate(WALLS, 1):
        t -= n * 0.0006          # tiny differences stop overlapping corners flickering
        add_box(f"Wall {n}", (x1 + x2) / 2, (y1 + y2) / 2, 0, abs(x2 - x1) + t, abs(y2 - y1) + t,
                1.1 + n * 0.0006, (0.8, 0.8, 0.78), coll).hide_select = True
    for n, (x1, y1, x2, y2) in enumerate(_WINDOWS, 1):
        add_box(f"Window {n}", (x1 + x2) / 2 + OX, (y1 + y2) / 2 + OY, 0.75, abs(x2 - x1) + .06,
                abs(y2 - y1) + .06, .42, (0.3, 0.6, 0.85), coll).hide_select = True
    for name, x, y, w, d, h, z in FURNITURE:
        if name not in FIXED:    # movable furniture is added from real measurements instead
            continue
        ob = add_box(name, x, y, z + 0.01, w, d, h, (0.25, 0.32, 0.45), coll)
        ob.lock_location[2] = True
        ob.show_name = name not in FIXED
        ob.hide_select = name in FIXED
    add_markers(coll)


def add_markers(coll):
    """Put back whichever pieces the Wi-Fi map needs are missing."""
    for name in ("Mark A", "Mark B"):           # from older versions
        ob = bpy.data.objects.get(name)
        if ob:
            bpy.data.objects.remove(ob)
    for name in ("Gateway", "Start here", "Phone"):
        ob = bpy.data.objects.get(name)
        if ob and not ob.users_collection:      # deleted, but still in Blender's memory
            bpy.data.objects.remove(ob)
    if "Gateway" not in bpy.data.objects:
        add_box("Gateway", *ROUTER, 0.13, 0.13, 0.9, (0.75, 0.0, 0.25), coll).show_name = True
    if "Start here" not in bpy.data.objects:
        ob = bpy.data.objects.new("Start here", None)
        ob.empty_display_type, ob.empty_display_size = "SINGLE_ARROW", 0.6
        ob.location, ob.rotation_euler = (*START, 0.05), (math.pi / 2, 0, 0)    # points down the hall
        ob.show_name = ob.hide_select = True
        coll.objects.link(ob)
    if "Phone" not in bpy.data.objects:
        add_box("Phone", *START, 1.0, 0.16, 0.16, 0.3, (0.05, 0.35, 0.95), coll)


_reach = {}                      # reading cell -> how much it colours each floor point


def reach_of(cell, verts):
    """Weight of one reading on every floor point; zero where a wall is in between."""
    key = (cell, len(verts))
    if key not in _reach:
        px, py = cell[0] * CELL, cell[1] * CELL
        dx, dy = verts[:, 0] - px, verts[:, 1] - py
        d2 = dx * dx + dy * dy
        w = np.where(d2 < (REACH * 2) ** 2, np.exp(-d2 / (2 * (REACH / 2) ** 2)) + 1e-6, 0.0)
        for x1, y1, x2, y2, _t in WALLS:
            s1 = dx * (y1 - py) - dy * (x1 - px)
            s2 = dx * (y2 - py) - dy * (x2 - px)
            s3 = (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)
            s4 = (x2 - x1) * (verts[:, 1] - y1) - (y2 - y1) * (verts[:, 0] - x1)
            w[(s1 * s2 < 0) & (s3 * s4 < 0)] = 0.0
        _reach[key] = w
    return _reach[key]


def repaint():
    floor = bpy.data.objects.get("Heat floor")
    if floor is None:
        return
    me = floor.data
    verts = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", verts)
    verts = verts.reshape(-1, 3)
    # Merge readings into cells, so repeated visits average and long walks stay fast.
    bins = {}
    p = bpy.context.scene.wifi_map
    for x, y, s, kind in live.samples + placed(p):
        if kind != p.show:
            continue
        b = bins.setdefault((round(x / CELL), round(y / CELL)), [0.0, 0])
        b[0] += s
        b[1] += 1
    total, value = np.zeros(len(verts)), np.zeros(len(verts))
    for cell, (s, n) in bins.items():
        w = reach_of(cell, verts)
        total += w
        value += w * (s / n)
    out = []
    for t, v in zip(total, value):
        out.extend(colour(v / t, p.show) if t else (0.35, 0.35, 0.37, 1.0))
    me.color_attributes["Col"].data.foreach_set("color", out)
    me.update()


# ---------------------------------------------------------------- live web page
def mqtt_text(s):
    b = s.encode()
    return len(b).to_bytes(2, "big") + b


def mqtt_packet(kind, body):
    size, n = bytearray(), len(body)
    while True:
        n, digit = n >> 7, n & 127
        size.append(digit | (128 if n else 0))
        if not n:
            return bytes([kind]) + bytes(size) + body


def tls_context():
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:                         # Windows can lack a root certificate; Blender ships a full set
        import certifi
        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass
    return ctx


# Live walks are encrypted before they leave this PC. The key is random, lives in Blender's own settings folder
# and travels only inside the private link, after the #, which browsers never send to a server.
def _aes_tables():
    exp, log, x = [0] * 512, [0] * 256, 1
    for i in range(255):
        exp[i], log[x] = x, i
        x ^= (x << 1) ^ (0x11B if x & 0x80 else 0)
        x &= 0xFF
    exp[255:510] = exp[:255]
    box = [0] * 256
    for v in range(256):
        b = exp[255 - log[v]] if v else 0
        r = b
        for k in range(1, 5):
            r ^= ((b << k) | (b >> (8 - k))) & 0xFF
        box[v] = r ^ 0x63
    double = [((v << 1) ^ (0x1B if v & 0x80 else 0)) & 0xFF for v in range(256)]
    return np.array(box, np.uint8), np.array(double, np.uint8)


_SBOX, _DOUBLE = _aes_tables()
_SHIFT = np.array([0, 5, 10, 15, 4, 9, 14, 3, 8, 13, 2, 7, 12, 1, 6, 11])


def aes_ctr(key, start, data):
    """AES-256 in counter mode, as in NIST SP 800-38A. Blender ships no cryptography library."""
    words, rcon = [list(key[i:i + 4]) for i in range(0, 32, 4)], 1
    for i in range(8, 60):
        w = list(words[-1])
        if i % 8 == 0:
            w = [int(_SBOX[b]) for b in w[1:] + w[:1]]
            w[0] ^= rcon
            rcon <<= 1
        elif i % 8 == 4:
            w = [int(_SBOX[b]) for b in w]
        words.append([a ^ b for a, b in zip(words[i - 8], w)])
    keys = np.array(words, np.uint8).reshape(15, 16)
    n, first = (len(data) + 15) // 16, int.from_bytes(start, "big")
    s = np.frombuffer(b"".join(((first + i) % (1 << 128)).to_bytes(16, "big") for i in range(n)), np.uint8).reshape(n, 16)
    s = s ^ keys[0]
    for r in range(1, 15):
        s = _SBOX[s][:, _SHIFT]
        if r < 14:
            c = s.reshape(n, 4, 4)
            after = np.roll(c, -1, axis=2)
            s = (_DOUBLE[c] ^ _DOUBLE[after] ^ after ^ np.roll(c, -2, axis=2) ^ np.roll(c, -3, axis=2)).reshape(n, 16)
        s = s ^ keys[r]
    return (np.frombuffer(data, np.uint8) ^ s.reshape(-1)[:len(data)]).tobytes()


def derive(key, use):
    return hmac.new(key, f"apartment-wifi-map/{use}".encode(), hashlib.sha256).digest()


def seal(key, message):
    """Encrypt, then sign, so nobody without the link can read, change or invent a message."""
    message += b" " * (-len(message) % 4096)        # round sizes up: they would hint at what is going on
    start = secrets.token_bytes(16)
    body = b"\x02" + start + aes_ctr(derive(key, "encrypt"), start, message)
    return body + hmac.new(derive(key, "sign"), body, hashlib.sha256).digest()


def topic_of(key):
    return "wm/" + derive(key, "topic").hex()[:32]


def key_file():
    return os.path.join(bpy.utils.user_resource("CONFIG", create=True), "apartment_wifi_map.key")


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def windows_vault(data, lock):
    """Windows' own data protection: only this Windows account on this PC can unlock the result."""
    call = getattr(ctypes.WinDLL("crypt32"), "CryptProtectData" if lock else "CryptUnprotectData")
    call.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_uint32, ctypes.POINTER(_Blob)]
    held = ctypes.create_string_buffer(data, len(data))
    given, got = _Blob(len(data), ctypes.addressof(held)), _Blob()
    if not call(ctypes.byref(given), None, None, None, None, 1, ctypes.byref(got)):      # 1: never show a window
        raise OSError("Windows could not unlock the key")
    result = ctypes.string_at(got.data, got.size)
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free(got.data)
    return result


def live_key():
    """This PC's key, or None before the first link. A key that can't be read is an error, never quietly replaced:
    that would turn off every link already given out."""
    try:
        with open(key_file(), "rb") as f:
            kept = f.read()
    except FileNotFoundError:
        return None
    if len(kept) == 32:              # saved by version 1.3, or not on Windows
        if os.name == "nt":
            save_key(kept)
        return kept
    key = windows_vault(kept, lock=False) if os.name == "nt" and kept else b""
    if len(key) != 32:
        raise OSError("the key file is damaged")
    return key


def save_key(key):
    path = key_file()
    part = path + ".part"
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
        f.write(windows_vault(key, lock=True) if os.name == "nt" else key)
    os.replace(part, path)
    return key


def new_key():
    return save_key(secrets.token_bytes(32))


def private_link(key):
    return PAGE + "#live=" + base64.urlsafe_b64encode(key).decode().rstrip("=")


def relay_servers():
    """The relay is several servers that don't always pass messages on to each other, and a viewer may be on any of them."""
    found = socket.getaddrinfo(*RELAY, socket.AF_INET, socket.SOCK_STREAM)
    return sorted({a[4] for a in found})[:4]


def read_exactly(s, n):
    data = b""
    while len(data) < n:
        got = s.recv(n - len(data))
        if not got:
            raise OSError("relay closed the connection")
        data += got
    return data


def read_packet(s):
    kind, size, shift = read_exactly(s, 1)[0], 0, 0
    while True:
        digit = read_exactly(s, 1)[0]
        size |= (digit & 127) << shift
        shift += 7
        if not digit & 128:
            break
        if shift > 21:
            raise OSError("relay sent nonsense")
    if size > 65536:
        raise OSError("relay sent too much")
    return kind, read_exactly(s, size)


def merge(old, new):
    """The newest state, but never without readings that haven't gone out yet."""
    return {**new, "pts": old["pts"]} if old and "pts" in old and "pts" not in new else new


class Sender(threading.Thread):
    """Keeps one relay server up to date (MQTT 3.1.1) and waits for it to confirm each message. No bpy use here."""

    def __init__(self, key, server):
        super().__init__(daemon=True)
        self.key, self.server = key, server
        self.ok, self.done = False, False
        self.fresh = threading.Condition()
        self.state, self.last = None, False

    def give(self, state, last=False):
        with self.fresh:
            self.state, self.last = merge(self.state, state), self.last or last
            self.fresh.notify()

    def connect(self):
        raw = socket.create_connection(self.server, timeout=8)
        try:
            s = tls_context().wrap_socket(raw, server_hostname=RELAY[0])
            s.sendall(mqtt_packet(0x10, mqtt_text("MQTT") + bytes([4, 2, 0, 60]) + mqtt_text(secrets.token_hex(10))))
            kind, body = read_packet(s)
            if kind != 0x20 or len(body) != 2 or body[1]:
                raise OSError("relay refused the connection")
            return s
        except BaseException:
            raw.close()
            raise

    def send(self, s, number, state):
        mark = number.to_bytes(2, "big")
        s.sendall(mqtt_packet(0x32, mqtt_text(topic_of(self.key)) + mark
                              + seal(self.key, json.dumps(state, separators=(",", ":")).encode())))
        while read_packet(s) != (0x40, mark):       # its receipt; silence times out and starts over
            pass

    def run(self):
        sock, give_up, number = None, None, 0
        while True:
            with self.fresh:
                if self.state is None:
                    if self.last:
                        break
                    self.fresh.wait(1)
                state, self.state, last = self.state, None, self.last
            if state is None:
                continue
            try:
                if sock is None:
                    sock = self.connect()
                number = number % 65535 + 1
                self.send(sock, number, state)
                self.ok = True
            except OSError:
                self.ok = False
                if sock:
                    sock.close()
                sock = None
                give_up = give_up or (time.time() + 20 if last else None)
                if give_up and time.time() > give_up:
                    break
                with self.fresh:                    # keep it, but let anything newer win
                    self.state = merge(state, self.state) if self.state else state
                time.sleep(2)
        self.done = True
        if sock:
            try:
                sock.sendall(b"\xe0\x00")
                sock.close()
            except OSError:
                pass


class Broadcast:
    """Shares one walk through every relay server."""

    def __init__(self, key):
        self.key, self.senders = key, []
        self.lock = threading.Lock()
        self.state, self.last, self.time = None, False, 0

    def start(self):
        threading.Thread(target=self.open, daemon=True).start()

    def open(self):
        while not self.last or self.state:
            try:
                servers = relay_servers()
                break
            except OSError:                         # no internet yet
                if self.last:
                    return
                time.sleep(3)
        else:
            return
        with self.lock:
            self.senders = [Sender(self.key, server) for server in servers]
            for s in self.senders:
                if self.state:
                    s.give(self.state, self.last)
                s.start()

    def give(self, state, last=False):
        with self.lock:
            self.time = max(int(time.time() * 1000), self.time + 1)
            state = {**state, "t": self.time}       # the same on every server, so a viewer never counts one twice
            self.state, self.last = merge(self.state, state), self.last or last
            for s in self.senders:
                s.give(state, last)

    @property
    def status(self):
        ok, total = sum(s.ok for s in self.senders), len(self.senders)
        if not ok:
            return "connecting, nothing sent yet"
        return "live, encrypted" if ok == total else f"live on {ok} of {total} relay servers"


def share(p, state, pos=None, last=False):
    """Hand the walk so far to the web page: position twice a second, all readings once a second."""
    now = time.time()
    if live.web is None or not last and now - live.web_at < 0.45:
        return
    live.web_at = now
    out = {"v": 1, "walk": live.started, "state": state, "test": p.position_source == "SIM"}
    if pos:
        out["pos"] = [round(v, 2) for v in pos]
    for name, kind in (("q", "QUALITY"), ("s", "STRENGTH")):
        if kind in live.latest:
            out[name] = round(live.latest[kind])
    if last or now - live.web_full > 0.95:
        live.web_full = now
        every = live.samples[live.base:] + placed(p)
        out["pts"] = {}
        for name, kind, step in (("quality", "QUALITY", 2), ("strength", "STRENGTH", 1)):
            picked = [(x, y, v) for x, y, v, k in every if k == kind][::step][-3000:]
            out["pts"][name] = [n for x, y, v in picked for n in (round(x, 2), round(y, 2), round(v))]
    live.web.give(out, last)


# ---------------------------------------------------------------- lining up
# The phone's axes depend on how it was held when tracking started, so nothing is assumed about them.
# Two facts are enough: the first walk runs straight down the hall, and every room is on one side of it.
def unit(v):
    n = math.hypot(*v)
    return tuple(c / n for c in v)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def sideways(raw):
    """The part of a phone position that is not along the hall (still includes height)."""
    v = [a - b for a, b in zip(raw, live.origin)]
    k = dot(v, live.hall)
    return [a - k * h for a, h in zip(v, live.hall)]


def learn_side(raw):
    """The farthest the phone gets from the hall line shows which way the rooms are."""
    r = sideways(raw)
    if math.hypot(*r) > max(live.side_reach, 1.3):      # more than a change in height could explain
        live.side_reach, live.side = math.hypot(*r), unit(r)


def to_room(p, raw, fix=None):
    """Phone coordinates -> apartment coordinates."""
    v = [a - b for a, b in zip(raw, live.origin)]
    along = dot(v, live.hall)
    across = dot(v, live.side) if live.side else 0.0
    ux, uy = unit((HALL_END[0] - START[0], HALL_END[1] - START[1]))
    x, y = START[0] + ux * along - uy * across, START[1] + uy * along + ux * across
    return nudge([(x, y)], live.fix if fix is None else fix)[0]


# The hall direction and the starting spot are only roughly right, so the path is turned and shifted slightly
# until it stays inside the rooms and goes through doorways, not walls.
def nudge(points, fix):
    t = math.radians(fix[0])
    c, s = math.cos(t), math.sin(t)
    out = []
    for x, y in points:
        x, y = x - START[0], y - START[1]
        out.append((c * x - s * y + START[0] + fix[1], s * x + c * y + START[1] + fix[2]))
    return out


def misfit(path, joined, fix, leg=0):
    """How badly a path fits the apartment. path: N x 2 array, joined: which points follow on from the last,
    leg: how many of the first points are the walk to the end of the kitchen."""
    q = _nudge_array(path, fix)
    dx = np.maximum(np.maximum(_R[:, 0] - q[:, None, 0], q[:, None, 0] - _R[:, 2]), 0)
    dy = np.maximum(np.maximum(_R[:, 1] - q[:, None, 1], q[:, None, 1] - _R[:, 3]), 0)
    away = np.hypot(dx, dy)
    away[:leg, BEDROOM] = np.inf        # seen from the hall, a slightly turned path could pass for the bedroom
    outside = away.min(1)
    a, b = q[:-1][joined][:, None], q[1:][joined][:, None]
    u, v = _W[None, :, :2], _W[None, :, 2:4]

    def turn(p, q, r):
        return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0])
    crossed = ((turn(a, b, u) * turn(a, b, v) < 0) & (turn(u, v, a) * turn(u, v, b) < 0)).sum()
    return 400 * (outside ** 2).mean() + 0.05 * crossed + 0.004 * fix[0] ** 2 + fix[1] ** 2 + fix[2] ** 2


def _nudge_array(path, fix):
    t = math.radians(fix[0])
    m = np.array([[math.cos(t), math.sin(t)], [-math.sin(t), math.cos(t)]])
    return (path - START) @ m + START + fix[1:]


def fit_walls(points):
    """Best (turn, shift x, shift y) for a walked path. No bpy use, so it can run beside Blender."""
    thin = []
    for q in points:                    # one point every 4 inches is plenty, standing still counts once
        if not thin or math.dist(q, thin[-1]) > 0.1:
            thin.append(q)
    if len(thin) < 20:
        return (0.0, 0.0, 0.0)
    path = np.array(thin)
    joined = np.hypot(*np.diff(path, axis=0).T) < 0.8       # don't join across a gap in the readings
    far, leg = 0.0, 0
    for i, q in enumerate(thin):        # the first leg ends where the phone turns back
        d = math.dist(q, START)
        if d < far - 0.6:
            break
        if d > far:
            far, leg = d, i + 1
    if far < 6:                         # turned back early, so it says nothing about the kitchen
        leg = 0

    def cost(fix):
        return misfit(path, joined, fix, leg)
    best = min((cost(f), f) for f in ((a, x, y) for a in np.arange(-10, 10.1, 2.0)
                                      for x in np.arange(-.6, .61, .2) for y in np.arange(-.6, .61, .2)))
    for da, ds in ((1.0, 0.1), (0.5, 0.05), (0.25, 0.025)):
        for _ in range(3):
            c0, (a, x, y) = best
            best = min([best] + [(cost(f), f) for f in ((a + i * da, x + j * ds, y + k * ds)
                                                       for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1))])
            if best[0] == c0:
                break
    return tuple(float(v) for v in best[1])


def unfixed(p):
    return [to_room(p, r, (0.0, 0.0, 0.0)) for r in live.current]


def refit(p, wait=False):
    """Fit this session to the walls: beside Blender during a walk, or right now at the end of one."""
    if not p.calibrated or live.origin is None or not live.settled:
        return
    if wait:
        if len(live.current) != live.fixed_at:
            live.fixed_at, live.fix = len(live.current), fit_walls(unfixed(p))
            live.fit_id += 1
        return
    if live.fitting or len(live.current) - live.fixed_at < 40:
        return
    live.fitting, live.fixed_at = True, len(live.current)
    live.fit_id += 1
    points, ticket = unfixed(p), live.fit_id

    def work():
        try:
            fix = fit_walls(points)
            if live.fit_id == ticket:       # not if the phone was started again meanwhile
                live.fix = fix
        finally:
            live.fitting = False
    threading.Thread(target=work, daemon=True).start()


_R, _W = np.array(ROOMS), np.array(WALLS)
BEDROOM = ROOM_NAMES.index("Bedroom")


def placed(p):
    if not p.calibrated or live.origin is None:
        return []
    out = []
    for *raw, s, kind in live.current:
        x, y = to_room(p, raw)
        if -0.5 < x < SIZE[0] + 0.5 and -0.5 < y < SIZE[1] + 0.5:
            out.append((x, y, s, kind))
    return out


def follow(p, raw, now):
    """Work out where the phone is from the walk itself: front door first, then straight down the hall."""
    if live.handled != live.session:            # the phone was started again
        refit(p, wait=True)
        live.samples += placed(p)
        live.current = []
        live.fix, live.fixed_at = (0.0, 0.0, 0.0), 0
        live.fit_id += 1
        live.handled, live.origin, live.far, live.settled = live.session, None, 0.0, False
        live.hall, live.side, live.side_reach = None, None, 0.0
        p.calibrated = False
    if not live.live_since:
        p.message = "Phone's camera tracking is not running yet"
        return
    if live.origin is None:
        p.message = "Stand still at the front door..."
        if now - live.live_since < 3:
            return
        live.origin = raw[:3]
        beep((1200, 600))
    if live.settled:
        learn_side(raw)
        return
    d = math.dist(raw[:3], live.origin)
    if d > max(live.far, 2.5):
        live.hall, live.far = unit([a - b for a, b in zip(raw, live.origin)]), d
        p.calibrated = True
    if not p.calibrated:
        p.message = "Walk straight down the hall to the end of the kitchen"
    elif d < live.far - 0.6 or d > 8.2:
        live.settled = True
        p.message = "Lined up. Walk through every room"
        beep((1200, 200), (1500, 200), (1800, 500))
    else:
        p.message = "Keep going to the end of the kitchen, then turn back"


# ---------------------------------------------------------------- main loop
def tick():
    """Blender drops a timer that raises, which would end a walk without a word. So report it and carry on."""
    try:
        return walk_step()
    except Exception as err:
        traceback.print_exc()
        live.sig_status = f"Problem, still recording: {type(err).__name__}"
        return 0.5


def walk_step():
    if not live.running:
        return None
    p = bpy.context.scene.wifi_map
    now = time.time()
    pos = None
    if p.position_source == "SIM":
        x, y, done = sim_position((now - live.sim_start) * p.sim_speed)
        pos = (x, y)
        live.pos_status = "Simulated walk" + (" finished" if done else "")
    else:
        done = False
        with live.lock:
            raw = live.raw
        if raw and now - raw[3] < STALE:
            follow(p, raw, now)
            if p.calibrated:
                pos = to_room(p, raw)
        elif raw and live.origin is not None:
            p.message = "Phone stopped. Go to the front door and tap Start on it"
    phone = bpy.data.objects.get("Phone")
    if pos and phone:
        phone.location[:2] = pos

    if p.position_source == "SIM":
        router = bpy.data.objects.get("Gateway")
        if pos and router:
            live.latest["STRENGTH"] = sim_signal(*pos, tuple(router.location[:2]))
            live.samples.append((*pos, live.latest["STRENGTH"], "STRENGTH"))
            live.sig_status = "simulated"
    elif live.origin is not None and raw:
        found = {"QUALITY": link_quality(now)}
        with live.lock:
            sig = live.signal
        if sig and sig[2] > live.last_seen and now - sig[2] < STALE:
            live.last_seen = sig[2]
            found["STRENGTH"] = sig[0]
        if now - raw[3] < 0.3:          # dropouts are marked where the phone reappears
            live.saved = False
            for kind, value in found.items():
                if value is not None:   # kept from the very start, placed once lined up
                    live.latest[kind] = value
                    live.current.append((*raw[:3], value, kind))
        if now - live.save_at > 10:
            autosave(final=now - raw[3] > 10)
        refit(p)
    moving = p.position_source == "SIM" or (raw and now - raw[3] < STALE)
    share(p, "walking" if pos else "lining up" if moving else "waiting", pos)
    if now - live.last_draw > 0.5:
        live.last_draw = now
        repaint()
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
    if done:
        end_share(p)
        live.running = False
        repaint()
        return None
    return 0.1


def write_csv(path, readings):
    """Write beside the target and swap it in, so a crash can't leave half a file."""
    part = path + ".part"
    try:
        with open(part, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["x_m", "y_m", "value", "kind"])
            w.writerows((round(x, 3), round(y, 3), round(v, 1), "quality_percent" if k == "QUALITY" else "signal_dbm")
                        for x, y, v, k in readings)
        os.replace(part, path)
    except OSError:
        if os.path.exists(part):
            os.remove(part)
        raise


def autosave(final=True):
    """Real walks go next to the .blend file: every 10 seconds, and lined up one last time at the end."""
    if live.saved or not bpy.data.filepath:
        return
    p = bpy.context.scene.wifi_map
    live.save_at = time.time()
    if final:
        refit(p, wait=True)
    readings = live.samples[live.base:] + placed(p)      # this walk only
    if not readings or not final and len(readings) == live.save_count:
        return
    try:
        write_csv(os.path.join(os.path.dirname(bpy.data.filepath), f"wifi_walk_{live.started}.csv"), readings)
    except OSError as err:                               # tried again in 10 seconds
        live.sig_status = f"Could not save walk: {err}"
        return
    live.save_count = len(readings)
    live.saved = final


def end_share(p):
    if p is not None:
        refit(p, wait=True)
    if live.web:
        share(p, "finished", last=True)
        live.web = None


@bpy.app.handlers.persistent
def before_opening(*_):
    """Opening another file ends Blender's timers, so finish the walk properly first."""
    if live.running:
        stop()


def stop():
    end_share(getattr(bpy.context.scene, "wifi_map", None))
    autosave()
    if not live.saved and live.running and bpy.data.filepath:       # one more try, if something held the file
        time.sleep(0.5)
        autosave()
    live.running = False
    live.run_id += 1
    live.samples += placed(bpy.context.scene.wifi_map)
    live.current = []
    live.fix, live.fixed_at = (0.0, 0.0, 0.0), 0


def lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))      # reserved address: picks a route, sends nothing
            return s.getsockname()[0]
    except OSError:
        return "unknown"


# ---------------------------------------------------------------- interface
class WifiMapSettings(bpy.types.PropertyGroup):
    position_source: EnumProperty(name="Position", items=[
        ("SIM", "Simulated walk", "Test without a phone"),
        ("FREED", "iPhone (FreeD)", "Live position from a FreeD tracker app")])
    show: EnumProperty(name="Show", items=[
        ("QUALITY", "Quality", "How smoothly the phone's data arrives"),
        ("STRENGTH", "Strength", "Signal the iPhone measures, in dBm")], update=lambda self, context: repaint())
    port: IntProperty(name="UDP port", default=40000, min=1024, max=65535)
    sim_speed: FloatProperty(name="Walk speed", default=2.0, min=0.5, max=50)
    message: StringProperty()
    calibrated: BoolProperty()
    share: BoolProperty(name="Share live on private link", default=True,
                        description="People with your private link see your position and the map while you walk. "
                                    "Nobody else can, including the relay that passes it on")
    show_settings: BoolProperty(name="Settings")


class WIFIMAP_OT_build(bpy.types.Operator):
    bl_idname = "wifimap.build"
    bl_label = "Reset apartment"
    bl_description = "Rebuild the empty apartment traced from the scan. Removes any furniture you added to it"

    def invoke(self, context, event):
        if COLL in bpy.data.collections:
            return context.window_manager.invoke_confirm(self, event)
        return self.execute(context)

    def execute(self, context):
        stop()
        live.samples.clear()
        cube = bpy.data.objects.get("Cube")
        if cube:
            cube.hide_set(True)
            cube.hide_render = True
        build(context)
        context.scene.unit_settings.system = "IMPERIAL"
        area = context.area
        if area and area.type == "VIEW_3D":
            area.spaces.active.shading.type = "SOLID"
            area.spaces.active.shading.color_type = "VERTEX"
            r3d = area.spaces.active.region_3d
            r3d.view_perspective = "PERSP"
            r3d.view_location = Vector((SIZE[0] / 2, SIZE[1] / 2, 0))
            r3d.view_distance = 17
        return {"FINISHED"}


class WIFIMAP_OT_scan(bpy.types.Operator):
    bl_idname = "wifimap.scan"
    bl_label = "Switch model / photo scan"
    bl_description = "Swap the simple model for the photo-real scan. The heat map stays visible"

    def execute(self, context):
        scan = bpy.data.collections.get("Scan")
        if scan is None:
            self.report({"ERROR"}, "Open Apartment.blend to use the scan")
            return {"CANCELLED"}
        show = scan.hide_viewport
        scan.hide_viewport = not show
        keep = ("Heat floor", "Phone", "Start here", "Gateway")
        for ob in bpy.data.collections[COLL].objects:
            if ob.name not in keep:
                ob.hide_viewport = show
        if context.area and context.area.type == "VIEW_3D":
            shading = context.area.spaces.active.shading
            shading.type = "MATERIAL" if show else "SOLID"
            if not show:
                shading.color_type = "VERTEX"
        return {"FINISHED"}


class WIFIMAP_OT_start(bpy.types.Operator):
    bl_idname = "wifimap.start"
    bl_label = "Start"

    def execute(self, context):
        if "Heat floor" not in bpy.data.objects:
            self.report({"ERROR"}, "Build the apartment first")
            return {"CANCELLED"}
        add_markers(bpy.data.objects["Heat floor"].users_collection[0])
        p = context.scene.wifi_map
        stop()
        if live.source != p.position_source:    # never mix simulated and real readings
            live.samples.clear()
        live.source = p.position_source
        live.base = len(live.samples)
        live.latest = {}
        live.sig_status = ""
        live.started = time.strftime("%Y-%m-%d_%H%M%S")
        if p.position_source == "SIM":
            p.show = "STRENGTH"
        live.arrivals.clear()
        live.saved, live.save_at, live.save_count = True, time.time(), 0
        live.running = True
        live.sim_start = time.time()
        live.last_seen = 0.0
        live.raw = live.signal = None
        live.phone_ip = ""
        live.session = live.handled = 0
        live.live_since, live.origin, live.far, live.settled = 0.0, None, 0.0, False
        live.hall, live.side, live.side_reach = None, None, 0.0
        p.calibrated = False
        p.message = ""
        if p.position_source == "FREED":
            p.message = "Ready. Go to the front door and tap Start on the phone"
            threading.Thread(target=position_worker, daemon=True,
                             args=(live.run_id, p.port)).start()
        if p.position_source == "FREED":
            threading.Thread(target=signal_worker, daemon=True, args=(live.run_id, p.port + 1)).start()
        live.web_at = live.web_full = 0.0
        if p.share:
            try:                     # a walk must record even when it can't be shared
                key = live_key()
                live.web_note = "" if key else "copy the private link first"
            except OSError as err:
                key, live.web_note = None, f"key problem: {err}"
            if key:
                live.web = Broadcast(key)
                live.web.start()
        if not bpy.app.timers.is_registered(tick):
            bpy.app.timers.register(tick)
        return {"FINISHED"}


class WIFIMAP_OT_link(bpy.types.Operator):
    bl_idname = "wifimap.link"
    bl_label = "Copy private link"
    bl_description = "Copy the link for watching walks live. Give it only to people you trust"

    def execute(self, context):
        try:
            key = live_key() or new_key()
        except OSError as err:
            self.report({"ERROR"}, f"Key problem: {err}. The button beside this one makes a new link")
            return {"CANCELLED"}
        context.window_manager.clipboard = private_link(key)
        self.report({"INFO"}, "Private link copied. Anyone who gets it can watch, so send it privately")
        return {"FINISHED"}


class WIFIMAP_OT_new_link(bpy.types.Operator):
    bl_idname = "wifimap.new_link"
    bl_label = "New private link"
    bl_description = "Make a new link. Everyone using the old one stops seeing walks"

    @classmethod
    def poll(cls, context):
        return not live.running

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        try:
            context.window_manager.clipboard = private_link(new_key())
        except OSError as err:
            self.report({"ERROR"}, f"Could not save the new key: {err}. The old link still works")
            return {"CANCELLED"}
        self.report({"INFO"}, "Old link turned off. New link copied")
        return {"FINISHED"}


class WIFIMAP_OT_stop(bpy.types.Operator):
    bl_idname = "wifimap.stop"
    bl_label = "Stop"

    def execute(self, context):
        stop()
        repaint()
        return {"FINISHED"}


class WIFIMAP_OT_clear(bpy.types.Operator):
    bl_idname = "wifimap.clear"
    bl_label = "Clear readings"

    @classmethod
    def poll(cls, context):
        return not live.running

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        live.samples.clear()
        live.current.clear()
        live.base = 0
        repaint()
        return {"FINISHED"}


class WIFIMAP_OT_save(bpy.types.Operator):
    bl_idname = "wifimap.save"
    bl_label = "Save readings (CSV)"
    filepath: StringProperty(subtype="FILE_PATH")

    def invoke(self, context, event):
        self.filepath = "wifi_readings.csv"
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        write_csv(self.filepath, live.samples + placed(context.scene.wifi_map))
        return {"FINISHED"}


class WIFIMAP_PT_panel(bpy.types.Panel):
    bl_label = "WiFi Map"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "WiFi Map"

    def draw(self, context):
        p, lay = context.scene.wifi_map, self.layout
        big = lay.column()
        big.scale_y = 1.8
        if live.running:
            big.operator("wifimap.stop", icon="PAUSE")
        else:
            big.operator("wifimap.start", icon="PLAY")
        info = lay.box().column(align=True)
        if p.message:
            words, line = p.message.split(), ""
            for w in words:                     # wrap, so the instruction is never cut off
                if len(line) + len(w) > 30:
                    info.label(text=line)
                    line = ""
                line = f"{line} {w}".strip()
            info.label(text=line)
            info.separator()
        info.label(text=f"Position: {live.pos_status or 'off'}")
        info.label(text=f"Strength: {live.sig_status or 'off'}")
        info.label(text=f"Live link: {live.web.status if live.web else live.running and p.share and live.web_note or 'off'}")
        count = len(live.samples) + len(live.current)
        now = []
        if "QUALITY" in live.latest:
            now.append(f"Quality {live.latest['QUALITY']:.0f}%")
        if "STRENGTH" in live.latest:
            now.append(f"{live.latest['STRENGTH']:.0f} dBm")
        if now:
            info.label(text="  ".join(now))
        lay.row(align=True).prop(p, "show", expand=True)
        lay.label(text="Green smooth, red dropping out" if p.show == "QUALITY"
                  else f"Green {STRONG:.0f} strong, red {WEAK:.0f} weak")
        tick_box = lay.row()
        tick_box.enabled = not live.running
        tick_box.prop(p, "share")
        links = lay.row(align=True)
        links.operator("wifimap.link", icon="COPYDOWN")
        links.operator("wifimap.new_link", text="", icon="FILE_REFRESH")
        row = lay.row(align=True)
        row.enabled = bool(count)
        row.operator("wifimap.save")
        clear = row.row(align=True)
        clear.enabled = not live.running         # the line-up needs the whole walk
        clear.operator("wifimap.clear")
        lay.operator("wifimap.scan", icon="VIEW3D")
        lay.prop(p, "show_settings", icon="TRIA_DOWN" if p.show_settings else "TRIA_RIGHT", emboss=False)
        if not p.show_settings:
            return
        box = lay.column(align=True)
        box.enabled = not live.running
        box.prop(p, "position_source")
        if p.position_source == "SIM":
            box.prop(p, "sim_speed")
        else:
            box.prop(p, "port")
            box.label(text=f"This PC: {lan_cache()}")
            box.label(text=f"Shortcut port: {p.port + 1}")
        box.separator()
        box.separator()
        box.operator("wifimap.build", icon="HOME")
        raw = live.raw
        if raw:
            lay.label(text="Phone (ft): " + "  ".join(f"{k} {v * 3.28:.1f}" for k, v in zip("XYZ", raw)))


_ip = [0.0, ""]


def lan_cache():
    if time.time() - _ip[0] > 10:
        _ip[:] = [time.time(), lan_ip()]
    return _ip[1]


CLASSES = (WifiMapSettings, WIFIMAP_OT_build, WIFIMAP_OT_scan, WIFIMAP_OT_start, WIFIMAP_OT_stop,
           WIFIMAP_OT_link, WIFIMAP_OT_new_link,
           WIFIMAP_OT_clear, WIFIMAP_OT_save, WIFIMAP_PT_panel)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.wifi_map = PointerProperty(type=WifiMapSettings)
    bpy.app.handlers.load_pre.append(before_opening)


def unregister():
    stop()
    bpy.app.handlers.load_pre.remove(before_opening)
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    del bpy.types.Scene.wifi_map
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    register()
