"""Opens index.html in a real browser and plays live walks to it through a private relay.

Run with:  cd tests && npm install && pip install playwright bpy numpy && playwright install chromium && python test_page.py
Set CHROME to use an installed browser instead.
"""
import base64, json, os, pathlib, re, subprocess, sys, time
from playwright.sync_api import sync_playwright

here = pathlib.Path(__file__).resolve().parent
relay = subprocess.Popen(["node", "relay.js"], cwd=here, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
port, plain = map(int, relay.stdout.readline().split())
island = subprocess.Popen(["node", "relay.js"], cwd=here, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
_, island_plain = map(int, island.stdout.readline().split())       # a second relay server that doesn't talk to the first
sys.path[:0] = [str(here.parent / "page"), str(here.parent / "blender")]
import build
import apartment_wifi_map as addon        # the page must understand what the add-on really sends

local_relay = f"ws://127.0.0.1:{port}"
html = (here.parent / "index.html").read_text(encoding="utf-8")
assert build.lock(html) == html, "index.html is out of date: run page/build.py"
html = build.lock(html.replace("wss://broker.emqx.io:8084/mqtt", local_relay + "/mqtt"), local_relay)
KEY, OTHER = bytes(range(32)), bytes(32)
LINK = addon.private_link(KEY).split("/")[-1]
SITE = "http://127.0.0.1/wifi-map/"
extra = "wifi_walk_2026-12-31_181500.csv"        # a walk uploaded after the page was built


def site(route):
    name = route.request.url.removeprefix(SITE)
    if not name:
        route.fulfill(body=html, content_type="text/html")
    elif name.startswith("lib/"):
        route.fulfill(path=here.parent / name, content_type="text/javascript")
    else:
        assert name == "data/" + extra, name
        rows = [f"{1 + i % 5 * .1:.2f},{6 + i * .1:.2f},{-40 - i},signal_dbm" for i in range(20)] + ["2,8,97,quality_percent"]
        route.fulfill(body="x_m,y_m,value,kind\r\n" + "\r\n".join(rows) + "\r\n", content_type="text/csv")


def listing(route):
    names = [f.name for f in (here.parent / "data").iterdir()] + [extra, "notes.txt"]
    route.fulfill(json=[{"name": n} for n in names], headers={"Access-Control-Allow-Origin": "*"})


def raw(data):
    relay.stdin.write(f"pub {addon.topic_of(KEY)} {base64.b64encode(data).decode()}\n")


def send(state, quality=(), strength=(), key=KEY, late=0, **more):
    body = dict(v=1, walk="t1", test=False, state=state, pts=dict(quality=list(quality), strength=list(strength)),
                t=int(time.time() * 1000) - late, **more)
    data = addon.seal(key, json.dumps(body).encode())
    raw(data)
    time.sleep(.01)
    return data


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROME"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox",
        "--disable-features=LocalNetworkAccessChecks,LocalNetworkAccessChecksWebSockets"])
    g = browser.new_page(viewport=dict(width=390, height=800))
    errors = []
    g.on("pageerror", lambda e: errors.append(str(e)))
    g.route(SITE + "**", site)
    g.route("https://api.github.com/**", listing)
    visited = []
    g.on("request", lambda r: visited.append(r.url))
    refused = []
    g.on("requestfailed", lambda r: refused.append(r.url) if r.failure == "csp" else None)
    g.on("websocket", lambda w: visited.append(w.url))
    g.goto(SITE)

    def until(check, arg=None, timeout=60):     # Playwright's own waiting needs eval, which the page forbids
        end = time.time() + timeout
        def met():
            try:
                return g.evaluate(check, arg)
            except Exception as err:            # opening the private link reloads the page
                if "navigation" not in str(err):
                    raise
        while not met():
            if time.time() > end:
                raise TimeoutError(check)
            time.sleep(.1)

    def see(what, live, results, layer):
        try:
            until("""([live, results, layer]) => document.getElementById('livetext').textContent.startsWith(live)
                && document.getElementById('pick').selectedOptions[0].text.startsWith(results)
                && document.querySelector('[aria-pressed=true]').textContent === layer""", [live, results, layer], timeout=5)
        except Exception:
            raise AssertionError(what + ": " + g.inner_text("header"))
        print("ok:", what)

    until("() => window.ready")
    S, Q = "Signal strength", "Connection quality"
    see("without the link: saved walks only", "Saved walks", "All walks", S)
    send("walking", [2, 6, 98], [2, 6, -50])
    g.wait_for_timeout(1500)
    assert not any("ws:" in u or "mqtt" in u for u in visited), "no contact with the relay without the link"
    assert all(u.startswith((SITE, "https://api.github.com/")) for u in visited), visited
    print("ok: contacts nobody but GitHub")
    g.evaluate("""() => { for (const src of ['https://ads.example/a.js', 'data:text/javascript,window.ad=1']) document.head.append(Object.assign(document.createElement('script'), {src}));
        document.head.append(Object.assign(document.createElement('script'), {textContent: 'window.ad=2'}));
        document.body.append(Object.assign(document.createElement('iframe'), {src: 'https://ads.example/'}), Object.assign(new Image(), {src: 'https://ads.example/pixel.png'}));
        const d = document.createElement('div'); d.innerHTML = '<img src=x onerror="window.ad=3">'; document.body.append(d);
        window.leak = fetch('https://ads.example/collect').then(() => 'sent', () => 'blocked') }""")
    g.wait_for_timeout(1000)
    assert g.evaluate("window.ad") is None and g.evaluate("window.leak") == "blocked" and all(u in refused for u in visited if "ads.example" in u), visited
    print("ok: injected ads, trackers and scripts are blocked")
    g.goto(SITE + LINK)
    g.wait_for_timeout(1000)
    until("() => window.ready")
    see("opens on combined strength", "Not live", "All walks", S)
    assert "live" not in g.evaluate("location.href"), "the key must leave the address bar"
    g.goto(SITE)
    until("() => window.ready")
    see("the link is remembered in this browser", "Not live", "All walks", S)
    saved = "() => localStorage.getItem('wifi-live-key')"
    asked = []
    g.once("dialog", lambda q: (asked.append(q.message), q.dismiss()))
    g.goto(SITE + addon.private_link(OTHER).split("/")[-1])
    g.wait_for_timeout(1500)
    until("() => window.ready")
    assert asked and g.evaluate(saved) == LINK.split("=")[1] and "live" not in g.evaluate("location.href")
    print("ok: a stranger's link can't quietly replace mine")
    g.once("dialog", lambda q: q.accept())
    g.goto(SITE + addon.private_link(OTHER).split("/")[-1])
    g.wait_for_timeout(1500)
    assert g.evaluate(saved) != LINK.split("=")[1]
    g.once("dialog", lambda q: q.accept())
    g.goto(SITE + LINK)
    g.wait_for_timeout(1500)
    until("() => window.ready")
    see("a new link replaces the old one when I agree", "Not live", "All walks", S)
    until("() => [...document.querySelectorAll('#pick option')].some(o => o.text.startsWith('Dec 31, 6:15 PM (partial'))")
    assert "Dec 31" in g.inner_text("#pick option:nth-child(2)"), "newest walk comes first"
    print("ok: a walk uploaded to GitHub appears by itself")
    g.click("#rooms summary")
    table = g.inner_text("#roomrows")
    assert all(r in table for r in ("Kitchen", "Hall", "Living room", "Bathroom", "Bedroom")) and "dBm" in table and "Closet" not in table, table
    g.screenshot(path=os.environ.get("SHOT", os.devnull) + ".png") if os.environ.get("SHOT") else None
    g.click("#rooms summary")
    print("ok: summary by room")
    g.wait_for_timeout(1500)
    before = g.evaluate("window.drawn")
    g.wait_for_timeout(1000)
    assert g.evaluate("window.drawn") - before <= 1, "nothing moves, so nothing should be drawn"
    print("ok: rests when nothing moves")
    spot = lambda: [float(v) for v in re.findall(r"-?[\d.]+(?=px)", g.evaluate("document.querySelector('.tag').style.transform"))]
    start = spot()
    g.mouse.move(200, 400); g.mouse.down(); g.mouse.move(280, 420, steps=5); g.mouse.up()
    drawn = -1
    while drawn != (drawn := g.evaluate("window.drawn")):
        time.sleep(.7)          # still gliding
    turned = spot()
    g.set_viewport_size(dict(width=390, height=740)); g.wait_for_timeout(700)
    g.set_viewport_size(dict(width=390, height=800)); g.wait_for_timeout(700)
    print("label at", start, turned, spot())
    assert max(abs(a - b) for a, b in zip(start, turned)) > 20 and max(abs(a - b) for a, b in zip(spot(), turned)) < 2, "resizing must keep the viewer's angle"
    print("ok: resizing keeps the viewer's angle")
    walks = g.eval_on_selector_all("#pick option", "o => o.map(x => x.value)")
    for v in walks:
        g.select_option("#pick", v)
        assert not g.inner_text("#sub").startswith("0 "), v
    oldest = g.eval_on_selector("#pick option[value='0']", "o => o.text")
    g.select_option("#pick", "0")
    see("walk without strength shows quality", "Not live", oldest, Q)
    g.select_option("#pick", "all")
    see("and strength returns afterwards", "Not live", "All walks", S)

    send("waiting")
    see("idle Blender doesn't take over the page", "Live: waiting", "All walks", S)
    send("lining up", q=98)
    see("phone starts: page switches to the walk", "Live: finding", "Live walk", S)
    send("walking", [2, 6, 98], q=98, pos=[2, 6])
    see("quality fills in while the Shortcut is off", "Live now: quality 98%", "Live walk", Q)
    send("walking", [2, 6, 98], [2, 6, -50], q=98, s=-50, pos=[2, 6])
    see("strength shows once it arrives", "Live now: quality 98%, -50 dBm", "Live walk", S)
    g.select_option("#pick", "all")
    send("walking", [2, 6, 98], [2, 6, -50], q=98)
    see("viewer can look at old results meanwhile", "Live now", "All walks", S)
    g.select_option("#pick", "live")
    send("finished", [2, 6, 98], [2, 6, -50])
    see("walk ends", "Walk finished", "Walk just finished", S)
    assert g.is_visible("#play")

    recorded = send("walking", [2, 6, 98], [2, 6, -50], pos=[2, 6])
    see("live again", "Live now", "Live walk", S)
    send("finished", [2, 6, 98], [2, 6, -50])
    see("and ended", "Walk finished", "Walk just finished", S)
    broken = bytearray(recorded); broken[40] ^= 1
    for data in (b"", b"junk" * 50, recorded, bytes(broken), json.dumps(dict(v=1, walk="x", state="walking")).encode()):
        raw(data)
    send("walking", [2, 6, 1], [2, 6, -99], key=OTHER)
    send("walking", [2, 6, 1], [2, 6, -99], late=600000)
    g.wait_for_timeout(1500)
    see("fake, changed, replayed and old messages are ignored", "Walk finished", "Walk just finished", S)
    g.reload()
    until("() => window.ready")
    see("after a reload", "Not live", "All walks", S)
    raw(recorded)
    g.wait_for_timeout(1000)
    see("old messages stay refused after a reload", "Not live", "All walks", S)
    send("lining up", [1, 2, None, "<b>", 1e9, 3])
    see("odd values do no harm", "Live: finding", "Live walk", S)
    send("finished")

    # the add-on's own sender: two servers that don't pass messages on, with the page on just one of them
    class NoTLS:
        wrap_socket = staticmethod(lambda sock, server_hostname: sock)
    addon.tls_context = NoTLS
    for servers in ([("127.0.0.1", island_plain), ("127.0.0.1", plain)], [("127.0.0.1", plain), ("127.0.0.1", 9)]):
        addon.relay_servers = lambda: servers
        web = addon.Broadcast(KEY)
        web.start()
        walk = f"w{servers[1][1]}"
        for i in range(30):
            web.give(dict(v=1, walk=walk, state="walking", q=90 + i % 9, pos=[2, 6], **({} if i % 2 else dict(pts=dict(quality=[2, 6, 98] * (i + 1), strength=[2, 6, -50])))))
            time.sleep(.1)
        see("reaches the page whichever server it is on: " + web.status, "Live now", "Live walk", S)
        assert web.status == ("live, encrypted" if servers[1][1] != 9 else "live on 1 of 2 relay servers"), web.status
        web.give(dict(v=1, walk=walk, state="finished"), last=True)
        see("and it ends", "Walk finished", "Walk just finished", S)
    until("() => true")
    assert web.senders[0].done and web.senders[0].state is None

    relay.stdin.write("mute\n")
    g.wait_for_timeout(1000)
    send("lining up")
    g.wait_for_timeout(1000)
    assert "finding" not in g.inner_text("#livetext"), "mute should have worked"
    g.wait_for_timeout(36000)
    send("lining up")
    see("a silently lost connection repairs itself", "Live: finding", "Live walk", S)
    g.click("#forget")
    g.wait_for_timeout(1000)
    until("() => window.ready")
    see("the link can be forgotten", "Saved walks", "All walks", S)
    assert not errors, errors
    browser.close()
relay.stdin.close()
island.stdin.close()
print("ALL OK")
