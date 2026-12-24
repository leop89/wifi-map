"""Opens index.html in a real browser and plays live walks to it through a private relay.

Run with:  cd tests && npm install && pip install playwright && playwright install chromium && python test_page.py
Set CHROME to use an installed browser instead.
"""
import json, os, pathlib, re, subprocess, tempfile
from playwright.sync_api import sync_playwright

here = pathlib.Path(__file__).resolve().parent
relay = subprocess.Popen(["node", "relay.js"], cwd=here, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
port = relay.stdout.readline().strip()
html, swapped = re.subn(r"wss://broker\.emqx\.io:8084", f"ws://127.0.0.1:{port}", (here.parent / "index.html").read_text(encoding="utf-8"))
assert swapped == 1
page_file = pathlib.Path(tempfile.mkdtemp()) / "index.html"
page_file.write_text(html, encoding="utf-8")


def local(route):       # the pinned libraries come from node_modules, so the test needs no internet
    name, path = re.search(r"/npm/(three|mqtt)@[\d.]+/(.*)", route.request.url).groups()
    route.fulfill(path=here / "node_modules" / name / path, content_type="text/javascript", headers={"Access-Control-Allow-Origin": "*"})


def send(state, quality=(), strength=(), **more):
    body = dict(v=1, walk="t1", test=False, state=state, pts=dict(quality=list(quality), strength=list(strength)), **more)
    relay.stdin.write("pub " + json.dumps(body) + "\n")


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.environ.get("CHROME"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"])
    g = browser.new_page(viewport=dict(width=390, height=800))
    errors = []
    g.on("pageerror", lambda e: errors.append(str(e)))
    g.route("**/cdn.jsdelivr.net/**", local)
    g.goto(page_file.as_uri())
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
