"""Opens index.html in a real browser and plays live walks to it through a private relay.

Run with:  cd tests && npm install && pip install playwright && playwright install chromium && python test_page.py
Set CHROME to use an installed browser instead.
"""
import json, os, pathlib, re, subprocess
from playwright.sync_api import sync_playwright

here = pathlib.Path(__file__).resolve().parent
relay = subprocess.Popen(["node", "relay.js"], cwd=here, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
port = relay.stdout.readline().strip()
html, swapped = re.subn(r"wss://broker\.emqx\.io:8084", f"ws://127.0.0.1:{port}", (here.parent / "index.html").read_text(encoding="utf-8"))
assert swapped == 1
SITE = "http://127.0.0.1/wifi-map/"
extra = "wifi_walk_2026-12-31_181500.csv"        # a walk uploaded after the page was built


def site(route):
    name = route.request.url.removeprefix(SITE)
    if not name:
        route.fulfill(body=html, content_type="text/html")
    else:
        assert name == "data/" + extra, name
        rows = [f"{1 + i % 5 * .1:.2f},{6 + i * .1:.2f},{-40 - i},signal_dbm" for i in range(20)] + ["2,8,97,quality_percent"]
        route.fulfill(body="x_m,y_m,value,kind\r\n" + "\r\n".join(rows) + "\r\n", content_type="text/csv")


def listing(route):
    names = [f.name for f in (here.parent / "data").iterdir()] + [extra, "notes.txt"]
    route.fulfill(json=[{"name": n} for n in names], headers={"Access-Control-Allow-Origin": "*"})


def local(route):       # the pinned libraries come from node_modules, so the test needs no internet
    name, path = re.search(r"/npm/(three|mqtt)@[\d.]+/(.*)", route.request.url).groups()
    route.fulfill(path=here / "node_modules" / name / path, content_type="text/javascript", headers={"Access-Control-Allow-Origin": "*"})


def send(state, quality=(), strength=(), **more):
    body = dict(v=1, walk="t1", test=False, state=state, pts=dict(quality=list(quality), strength=list(strength)), **more)
    relay.stdin.write("pub " + json.dumps(body) + "\n")


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROME"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox",
        "--disable-features=LocalNetworkAccessChecks,LocalNetworkAccessChecksWebSockets"])
    g = browser.new_page(viewport=dict(width=390, height=800))
    errors = []
    g.on("pageerror", lambda e: errors.append(str(e)))
    g.route("**/cdn.jsdelivr.net/**", local)
    g.route(SITE + "**", site)
    g.route("https://api.github.com/**", listing)
    g.goto(SITE)
    g.wait_for_function("window.ready", timeout=60000)

    def see(what, live, results, layer):
        try:
            g.wait_for_function("""([live, results, layer]) => document.getElementById('livetext').textContent.startsWith(live)
                && document.getElementById('pick').selectedOptions[0].text.startsWith(results)
                && document.querySelector('[aria-pressed=true]').textContent === layer""", arg=[live, results, layer], timeout=5000)
        except Exception:
            raise AssertionError(what + ": " + g.inner_text("header"))
        print("ok:", what)

    S, Q = "Signal strength", "Connection quality"
    see("opens on combined strength", "Not live", "All walks", S)
    g.wait_for_function("[...document.querySelectorAll('#pick option')].some(o => o.text.startsWith('Dec 31, 6:15 PM (partial'))")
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
    g.wait_for_function("(() => { const d = window.drawn, w = window.was; window.was = d; return d === w })()", polling=700)   # settled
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

    relay.stdin.write('pub not json\npub {"v":1,"walk":"x","state":"walking","pts":{"quality":["<b>",1e9,null]},"pos":"no"}\n')
    see("junk from the open relay is harmless", "Live now", "Live walk", S)
    assert g.inner_text("#sub").startswith("0 ")

    relay.stdin.write("mute\n")
    g.wait_for_timeout(1000)
    send("lining up")
    g.wait_for_timeout(1000)
    assert "finding" not in g.inner_text("#livetext"), "mute should have worked"
    g.wait_for_timeout(36000)
    send("lining up")
    see("a silently lost connection repairs itself", "Live: finding", "Live walk", S)
    assert not errors, errors
    browser.close()
relay.stdin.close()
print("ALL OK")
