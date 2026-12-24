"""Run with: pip install bpy numpy cryptography, then python tests/test_addon.py"""
import json, math, socket, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
import bpy
import pathlib
HERE = pathlib.Path(__file__).resolve().parent; sys.path.insert(0, str(HERE.parent / "blender"))
import apartment_wifi_map as m
bpy.ops.wm.read_factory_settings(use_empty=True)
m.register()
m.RELAY = ("127.0.0.1", 9)       # tests never touch the public relay
S = bpy.context.scene; p = S.wifi_map; wm = bpy.context.window_manager

# 1. simulated walk
bpy.ops.wifimap.build(); bpy.ops.wifimap.build()
assert len(bpy.data.collections["Apartment"].objects) == 1+len(m.WALLS)+len(m._WINDOWS)+len(m.FIXED)+3
for k in('Gateway','Phone','Start here'):
    o=bpy.data.objects[k]
    for c in list(o.users_collection): c.objects.unlink(o)
p.position_source = "SIM"; p.sim_speed = 8; bpy.ops.wifimap.start()
worst = 0
assert all(bpy.data.objects[k].users_collection for k in('Gateway','Phone','Start here'))
while m.live.running:
    t = time.time(); m.tick(); worst = max(worst, time.time()-t); time.sleep(.02)
n = len(m.live.samples); sig = [s[2] for s in m.live.samples]
print("sim samples", n, "range", round(min(sig)), round(max(sig)), "slowest tick ms", round(worst*1000))
assert n > 50
sim_samples = list(m.live.samples)
bpy.ops.wifimap.save(filepath="/tmp/r.csv"); assert len(open("/tmp/r.csv").readlines()) == n+1

# 2. live path: mock gateway + fake phone with rotated, offset coordinates
import urllib.request, urllib.error
def send(v):
    try: return urllib.request.urlopen(f"http://127.0.0.1:{p_port+1}/{v}",timeout=3).status
    except urllib.error.HTTPError as e: return e.code
assert m.parse_rssi("/-58")==-58 and m.parse_rssi("/?rssi=-61.0")==-61 and m.parse_rssi("/%2D58")==-58
assert all(m.parse_rssi(x) is None for x in ("/","/abc","/-5","/-200","/../-58x"))
def packet(x, y, z):
    b = bytes([0xD1, 1]) + bytes(9) + b"".join(int(v*64000).to_bytes(3, "big", signed=True) for v in (x, y, z)) + bytes(8)
    return b + bytes([(0x40 - sum(b)) & 0xFF])
assert m.parse_freed(packet(1.5, -2.25, 1.4)) == (1.5, -2.25, 1.4)
assert m.parse_freed(b"junk") is None
import random
from mathutils import Quaternion
room=[*m.START]; mode={"origin":[0,0],"rot":Quaternion((1,0,0,0)),"off":True,"zero":False}
def to_raw(x,y):      # any phone pose at the start: random 3D rotation, plus a bobbing height
    if mode["zero"]: return (0,0,0)
    from mathutils import Vector
    return tuple(mode["rot"]@Vector((x-mode["origin"][0],y-mode["origin"][1],.12*math.sin(time.time()*3)+.03)))
def pose(): q=Quaternion([random.gauss(0,1) for _ in range(4)]); q.normalize(); return q
go=[True]
def phone():
    u=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    while go[0]:
        if not mode["off"]: u.sendto(packet(*to_raw(*room)),("127.0.0.1",p_port))
        time.sleep(1/30)
p_port = 40123
def spin(sec):
    e = time.time()+sec
    while time.time() < e: m.tick(); time.sleep(.05)
bpy.ops.wifimap.clear()
p.position_source = "FREED"; p.port = p_port
threading.Thread(target=phone, daemon=True).start()
bpy.ops.wifimap.start(); spin(1)
ph=bpy.data.objects["Phone"].location
def walk(*pts, v=5.0):
    for q in pts:
        a=tuple(room); n=max(1,int(math.dist(a,q)/v/.05))
        for i in range(1,n+1): room[:]=(a[0]+(q[0]-a[0])*i/n,a[1]+(q[1]-a[1])*i/n); m.tick(); time.sleep(.05)
def begin(**k):     # tap Start on the phone at the front door
    mode["off"]=True; spin(.3); room[:]=m.START; mode.update(origin=[*m.START],**k); mode["off"]=False
def check(where,tag):
    spin(.4); e=math.dist(ph[:2],where); print(tag,"error m",round(e,3),"|",p.message); assert e<.25
begin(zero=True); spin(1); assert "not running" in p.message; mode["zero"]=False
spin(3.6); assert "Walk straight" in p.message, p.message
walk(m.HALL_END); spin(.3); assert m.live.settled
walk(m._pt(-2.55,2.95),m._pt(1,2.95)); check(m._pt(1,2.95),"normal")
mode["off"]=True; spin(2.5); mode["off"]=False; walk(m._pt(2,3.5)); check(m._pt(2,3.5),"after Wi-Fi dropout"); assert m.live.session==m.live.handled and m.live.settled
assert "Waiting" in m.live.sig_status, m.live.sig_status
import concurrent.futures as cf
ex=cf.ThreadPoolExecutor(2); f1=ex.submit(send,"-57"); spin(.6); f2=ex.submit(send,"junk"); spin(.6); print("replies",f1.result(),f2.result()); assert (f1.result(),f2.result())==(200,400)
for _ in range(3): ex.submit(send,"-57"); spin(.5)
print("signal:",m.live.sig_status); assert m.live.sig_status.startswith("Receiving")
k1=len(m.live.current); kinds={q[4] for q in m.live.current}; print("kinds in one walk",kinds); assert kinds=={"QUALITY","STRENGTH"}; assert {q[3] for q in m.live.current if q[4]=="STRENGTH"}=={-57}
begin(rot=pose()); spin(3.6); assert len(m.live.samples)>=k1-2, "first session kept"
walk(m.HALL_END); walk(m._pt(-2.55,-.1),m._pt(-1.6,-.1),m._pt(-1.6,-1),m._pt(.3,-4),v=2.5); check(m._pt(.3,-4),"random pose 1, bedroom")
begin(rot=pose()); spin(3.6); walk(m._pt(-2.55,-2.0)); walk(m._pt(-2.55,2.95),m._pt(1,2.95),v=2.5); check(m._pt(1,2.95),"random pose 2, turned back early")
xs=[q[0] for q in m.live.samples+m.placed(p)]; print("readings",len(xs)); assert min(xs)>m.START[0]-.4
go[0] = False; spin(4.5); k2 = len(m.live.current); spin(2)
print("phone gone:", m.live.pos_status); assert len(m.live.current) == k2 and "front door" in p.message
bpy.ops.wifimap.stop()
bpy.ops.wm.save_as_mainfile(filepath="/tmp/t.blend")

# 2b. no password at all: Start must just work, and a rough patch must show as weak
go[0]=True; lossy=[False]; mode.update(rot=pose(),off=True)
def phone2():
    u=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); n=0
    while go[0]:
        n+=1
        if not mode["off"] and not (lossy[0] and n%18): u.sendto(packet(*to_raw(*room)),("127.0.0.1",p_port))
        time.sleep(1/30)
threading.Thread(target=phone2,daemon=True).start()
bpy.ops.wifimap.start(); n0=len(m.live.samples); spin(.5)
begin(); spin(3.6); walk(m.HALL_END); walk(m._pt(-2.55,2.95),m._pt(1,2.95),v=3); spin(1.5); good=m.live.latest["QUALITY"]
lossy[0]=True; walk(m._pt(3,2.95),v=.8); spin(1); bad=m.live.latest["QUALITY"]; lossy[0]=False
check(m._pt(3,2.95),"no password"); print("quality good/bad",round(good),round(bad),"readings",len(m.live.current)); assert good>75 and bad<45
go[0]=False; bpy.ops.wifimap.stop(); assert not any(q[3]=="STRENGTH" for q in m.live.samples[n0:]); 
# 2c. replay the real walk from 12/24 through the real code
import json
real=json.load(open(HERE / "walk_data.json"))["current"]
L=m.live; L.source="FREED"; p.show="QUALITY"; L.samples=[]; L.current=[]; L.session,L.handled=9,9; L.live_since=1; L.origin=real[0][:3]; L.far=0; L.settled=False; L.hall=L.side=None; L.side_reach=0; p.calibrated=False; 
for q in real[:-20]: m.follow(p,(*q[:3],0),1e9); L.current.append((*q,"QUALITY"))
pts=m.placed(p); print("real walk: placed",len(pts),"of",len(L.current)); assert len(pts)==len(L.current)
f=max(pts,key=lambda q:q[0]); k=min(pts,key=lambda q:q[1]); print("farthest into living room (ft from its hall wall)",round((f[0]-m._pt(-1.7,0)[0])*3.28,1),"| kitchen end wall gap ft",round((k[1]-m._pt(0,-5.06)[1])*3.28,1))
bad=[q for q in pts if not any(a-.05<=q[0]<=c+.05 and b-.05<=q[1]<=d+.05 for a,b,c,d in m.ROOMS)]; print("points outside any room",len(bad))
sim_samples=pts; L.current=[]; phone_at=pts[-1]

# 3. each walk gets its own file, even without closing Blender
import csv, glob, os, tempfile
d=tempfile.mkdtemp(); L.samples=[]; L.current=[]; L.origin=None; bpy.ops.wm.save_as_mainfile(filepath=d+"/a.blend"); p.share=False
for v in (10,20):
    bpy.ops.wifimap.start(); L.started=f"walk{v}"; L.samples+=[(1,1,v,"QUALITY")]*3; L.saved=False; bpy.ops.wifimap.stop()
got=[{r[2] for r in list(csv.reader(open(f)))[1:]} for f in sorted(glob.glob(d+"/*.csv"))]; print("files hold",got); assert got==[{"10"},{"20"}]
bpy.ops.wifimap.save(filepath=d+"/all.csv"); assert len(open(d+"/all.csv").readlines())==7, "manual save still holds everything"

# 4. a crooked start is straightened by the walls, live and in the saved file
def outside(pts): return sum(not any(a-.1<=x<=c+.1 and b-.1<=y<=e+.1 for a,b,c,e in m.ROOMS) for x,y in pts)
start=[q for q in real[:-20]]; a=math.radians(-5)
L.samples=[]; L.base=0; L.started="crooked"; L.source="FREED"; L.session,L.handled=11,11; L.live_since=1; L.origin=real[0][:3]; L.far=0; L.settled=False; L.hall=L.side=None; L.side_reach=0; L.fix=(0.,0.,0.); L.fixed_at=0; L.current=[]; p.calibrated=False
for q in start: m.follow(p,(*q[:3],0),1e9); L.current.append((*q,"QUALITY"))
s_=L.side; hl=L.hall; L.hall=tuple(math.cos(a)*u+math.sin(a)*w for u,w in zip(hl,s_)); L.side=tuple(math.cos(a)*w-math.sin(a)*u for u,w in zip(hl,s_))
U=m.unfixed(p); tilted=(L.hall,L.side); L.hall,L.side=hl,s_; true=m.unfixed(p); L.hall,L.side=tilted
gap=lambda X: sum(math.dist(x[:2],y) for x,y in zip(X,true))/len(true)
m.refit(p); t=time.time()
while L.fitting and time.time()-t<20: time.sleep(.05)
print("crooked start: average error m",round(gap(U),2),"->",round(gap(m.placed(p)),2),"fix",[round(v,2) for v in L.fix]); assert gap(U)>.3 and gap(m.placed(p))<.2
after=outside([q[:2] for q in m.placed(p)])
L.saved=False; m.autosave(); assert outside([(float(r[0]),float(r[1])) for r in list(csv.reader(open(d+"/wifi_walk_crooked.csv")))[1:]])==after
fix=L.fix; bpy.ops.wifimap.start(); assert L.fix==(0,0,0) and not L.current; bpy.ops.wifimap.stop()
assert m.fit_walls([(1,1)]*50)==(0,0,0)
# 5. nothing may lose a walk
def record(n=3): L.samples+=[(1,1,50,"QUALITY")]*n; L.saved=False
def saved(tag): return len(glob.glob(f"{d}/wifi_walk_{tag}.csv")) and len(open(f"{d}/wifi_walk_{tag}.csv").readlines())-1
bpy.ops.wifimap.start(); L.started="err"; record(); paint=m.repaint
def boom(): raise RuntimeError("test")
m.repaint=boom; L.last_draw=0; wait=m.tick(); m.repaint=paint; print("error in a tick: next try in",wait); assert wait and "still recording" in L.sig_status and L.running
swap=m.os.replace; tries=[]
def locked(*a): tries.append(1); raise PermissionError("locked")
m.os.replace=locked; m.autosave(final=False); m.os.replace=swap; assert not saved("err") and not L.saved and not glob.glob(d+"/*.part")
m.autosave(final=False); assert saved("err")==3; record(); m.autosave(final=False); assert saved("err")==6 and not L.saved
try: bpy.ops.wifimap.clear(); raise AssertionError("clear must be off during a walk")
except RuntimeError: pass
bpy.ops.wifimap.stop(); assert L.saved
bpy.ops.wifimap.start(); L.started="open"; record(4); bpy.ops.wm.open_mainfile(filepath=d+"/a.blend"); print("opening a file mid-walk: running",L.running,"rows kept",saved("open")); assert not L.running and saved("open")==4
assert len(m.ROOM_NAMES)==len(m.ROOMS)
# 6. privacy. NIST SP 800-38A F.5.5 (AES-256-CTR), then the library everyone uses, at awkward lengths
k=bytes.fromhex("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4"); c0=bytes.fromhex("f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff")
text=bytes.fromhex("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710")
assert m.aes_ctr(k,c0,text).hex()=="601ec313775789a5b7a7f504bbf3d228f443e3ca4d62b59aca84e990cacaf5c52b0930daa23de94ce87017ba2d84988ddfc9c58db67aada613c2dd08457941a6"
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
for n in (0,1,15,16,17,1000,30001):
    k,c,x=os.urandom(32),(b"\xff"*15+b"\xf0" if n==1000 else os.urandom(16)),os.urandom(n); assert m.aes_ctr(k,c,x)==Cipher(algorithms.AES(k),modes.CTR(c)).encryptor().update(x), n
t0=time.time(); sealed=m.seal(k,b"x"*30000); print("encrypting a full walk takes ms",round((time.time()-t0)*1000,1))
assert m.seal(k,b"same")!=m.seal(k,b"same") and b"xxxx" not in sealed
assert {len(m.seal(k,b"x"*n)) for n in (1,60,4096)}=={4096+49} and len(m.seal(k,b"x"*4097))==8192+49, "sizes are rounded up"
m.key_file=lambda: d+"/k"; assert m.live_key() is None; a=m.new_key(); assert len(a)==32 and m.live_key()==a and m.new_key()!=a and m.live_key()!=a
a=m.live_key()
# a key that can't be read is reported, never replaced, and the walk still records
p=bpy.context.scene.wifi_map; p.share=True; p.position_source="SIM"; open(d+"/k","wb").write(a[:20])
bpy.ops.wifimap.start(); assert L.running and L.web is None and "damaged" in L.web_note; m.tick(); bpy.ops.wifimap.stop(); assert open(d+"/k","rb").read()==a[:20]
try: bpy.ops.wifimap.link(); raise AssertionError("must refuse")
except RuntimeError: pass
os.remove(d+"/k"); bpy.ops.wifimap.start(); assert L.web is None and "copy" in L.web_note and not os.path.exists(d+"/k"); bpy.ops.wifimap.stop()
open(d+"/k","wb").write(a); bpy.ops.wifimap.start(); assert L.web and L.web.key==a; bpy.ops.wifimap.stop(); p.position_source="FREED"
assert a.hex() not in m.topic_of(a) and len(m.private_link(a).split("#live=")[1])==43
# only the phone being tracked, and only from inside the home
L.raw=None; L.phone_ip=""; assert m.from_phone("192.168.1.5") and not m.from_phone("8.8.8.8") and not m.from_phone("x")
L.raw=(0,0,0,time.time()); L.phone_ip="192.168.1.5"; assert m.from_phone("192.168.1.5") and not m.from_phone("192.168.1.6")
L.raw=(0,0,0,time.time()-11); assert m.from_phone("192.168.1.6"); L.raw=None; L.phone_ip=""
m.unregister(); print("ALL OK")
