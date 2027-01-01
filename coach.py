"""Wall Dribble Coach: reads an offline Rocket League match through RLBot v5 and reviews your wall air dribbles in the browser.

    python coach.py            start an offline training match and open the page
    python coach.py --review   look at saved attempts without the game
    python coach.py --demo     simulated attempts, to try the page without the game

Nothing is sent over the internet: the page is served on 127.0.0.1 and everything is saved in this folder.
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import queue
import random
import re
import socket
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
import zipfile
from collections import Counter, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import buttons
from analysis import GROUND, KMH, THRESHOLDS, TPS, Tick, WallDribble, axes, dot, flat_norm, norm, sub

VERSION = "0.5"
HERE = Path(__file__).resolve().parent
PORT, PORT_DEMO, PORT_REVIEW = 8491, 8492, 8493
MAX_TRIALS = 400

# One thing at a time: 3 good attempts out of the last 5 unlock the next step.
STEPS = [("Clean touch", "Push it up fast, touch it low on the wall with the middle of your nose, then jump."),
         ("Catch up fast", "Boost as soon as you leave the wall, even while air rolling."),
         ("Get under it", "Drop under the ball, then lift your nose into it."),
         ("Aim at goal", "Get on the far side of the ball, then push it towards the goal."),
         ("Carry it", "Tap boost after each touch and stay underneath.")]
RANKS = ("", "Bronze", "Silver", "Gold", "Platinum", "Diamond", "Champion", "Grand Champion", "Supersonic Legend")
SETTINGS = {"wait": (3, 5, 8, 0), "speed": (100, 75, 50), "wall": ("left", "right", "both"),
            "ball": ("far", "near", "angled", "bounce", "rolling", "random", "free"), "rank": RANKS}


def read_json(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (ValueError, OSError) as e:
        print(f"[!] Can't read {p.name} ({e}), using defaults.")
        return default


class Coach:
    """Connects the data source, the analysis and the page."""

    def __init__(self, demo=False, review=False, folder=HERE):
        self.demo, self.review, self.folder = demo, review, folder
        self.cfg = {"launcher": None, "key": "key:119", "step": 0, "hist": [], "back": 0} | {k: v[0] for k, v in SETTINGS.items()}
        if not demo:
            self.cfg |= read_json(folder / "config.json", {})
        for k, v in SETTINGS.items():
            if self.cfg.get(k) not in v:
                self.cfg[k] = v[0]
        if not buttons.valid(self.cfg["key"]):
            self.cfg["key"] = "key:119"
        self.wd = WallDribble(read_json(HERE / "thresholds.json", THRESHOLDS))
        self.active = demo                            # nothing is moved in the game until you press Start
        self.lock = threading.RLock()
        self.clients: set[queue.Queue] = set()
        self.trials: deque = deque(maxlen=MAX_TRIALS)
        self.raw: deque = deque(maxlen=2400)          # last 20 s of data, for the 3D replay
        self.n = 0
        self.link = {"state": "wait", "msg": "Starting..."}
        self.place = self.launch_ball = self.set_speed = self.relaunch = None      # provided by the game source
        self.watcher = None
        self.reset_at = None
        self.start = None                             # what happened since the ball and car were last placed
        self.last_live = 0.0
        self.steps_dt: deque = deque(maxlen=600)
        self.prev = None
        self.films = folder / "trials"
        self.memory: dict = {}                        # demo films

    # -- page updates -------------------------------------------------------------
    def send(self, kind, data):
        msg = f"event: {kind}\ndata: {json.dumps(data)}\n\n".encode()
        with self.lock:
            for q in list(self.clients):
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    self.clients.discard(q)

    def status(self, state, msg):
        if (state, msg) != (self.link["state"], self.link["msg"]):
            self.link = {"state": state, "msg": msg}
            print(f"[{state}] {msg}")
            self.send("status", self.link)

    def state(self):
        with self.lock:
            return {"cfg": {**{k: self.cfg[k] for k in SETTINGS}, "key_name": buttons.label(self.cfg["key"])}, "ranks": RANKS[1:],
                    "active": self.active, "link": self.link, "demo": self.demo, "review": self.review, "can_place": self.place is not None,
                    "trials": list(self.trials)[-60:], "summary": self.summary(), "path": self.path()}

    def path(self):
        i = max(0, min(len(STEPS), int(self.cfg["step"])))
        return {"i": i, "streak": min(3, sum(self.cfg["hist"])), "names": [x[0] for x in STEPS],
                "cue": STEPS[i][1] if i < len(STEPS) else "Full move: from the wall to the goal."}

    def summary(self):
        es = list(self.trials)
        out = {"n": len(es), "ok": sum(e["full"] for e in es)}
        ko = [e["title"] for e in es if not e["full"]][-20:]
        if ko:
            name, k = Counter(ko).most_common(1)[0]
            out["common"] = {"name": name, "n": k, "of": len(ko)}
        return out

    def _step(self, e):
        """Keep only the current step in the verdict: one piece of advice at a time."""
        steps, root = e.pop("steps"), e.pop("root", None)
        e["passed"] = [x["ok"] for x in steps] if steps else None       # kept in the data
        e["full"] = e["verdict"] == "success"
        goal = e["title"] if e["title"].startswith("Goal!") else None
        i = self.path()["i"]
        if root:
            e["focus"] = root[1]["moment"]
        if not steps or i >= len(STEPS):
            return
        hist, back = list(self.cfg["hist"]), self.cfg["back"]
        # an earlier step that clearly failed comes first: the rest means nothing without it
        j = i if steps[i]["ok"] else next((n for n in range(i) if steps[n]["severe"]), i)
        k = steps[j]
        ok = k["ok"] and j == i
        if i == len(STEPS) - 1 and j == i and not ok:            # last step: name the mistake you didn't recover from
            j, k = root
        hist, back = (hist + [int(ok)])[-5:], back + 1 if k.get("severe") and j < i else 0
        e |= {"verdict": "success" if ok else "fail", "title": k["title"], "key": k["key"], "step": j, "advice": k["advice"],
              "compare": k["compare"], "focus": k["moment"]}
        if ok:
            if e["full"]:
                e["title"] = goal or "All steps done"
            if sum(hist) >= 3:
                i, hist = i + 1, []
                e["advice"] = f"Step cleared! Next: {STEPS[i][1]}" if i < len(STEPS) else "Last step cleared. Now go for the full move."
            else:
                e["advice"] = f"Do it again. {3 - sum(hist)} more to move on."
        elif back >= 3:
            i, back, hist = j, 0, []
            e["advice"] += f" Going back to step {j + 1}."
        self.cfg |= {"step": i, "hist": hist, "back": back}
        self.save_cfg()

    # -- game data ----------------------------------------------------------------
    @property
    def free(self):
        return self.cfg["ball"] == "free"

    def tick(self, t: Tick, playable=True):
        with self.lock:
            self.wd.free = self.free
            if self.prev and 0 < t.f - self.prev.f < 60:
                self.steps_dt.append(t.f - self.prev.f)
            self.raw.append(t)
            # one verdict per placement: whatever follows is not a new attempt
            waiting = self.start and self.start.get("done") and self.cfg["wait"] and self.place and not self.free
            if self.active and not waiting:
                for e in self.wd.tick(t):
                    self._add(e, t)
            self._follow(t, playable)
            self.prev = t
            now = time.monotonic()
            if now - self.last_live > 0.1:
                self.last_live = now
                dt = sum(self.steps_dt) / len(self.steps_dt) if self.steps_dt else 1
                self.send("live", {"v": round(flat_norm(t.vel) * KMH), "boost": round(t.boost), "hz": round(TPS / dt),
                                   "r": None if self.reset_at is None else round(max(0, self.reset_at - now), 1)})

    def _add(self, e, t):
        self.n += 1
        e |= {"id": self.n, "h": time.strftime("%H:%M"), "ball": self.cfg["ball"], "speed": self.cfg["speed"], "feedback": None}
        self._step(e)
        self._film(e, t)
        self.trials.append(e)
        if self.start:
            self.start["done"] = True
        self.send("trial", {"trial": e, "summary": self.summary(), "path": self.path()})
        if self.cfg["wait"] and self.place and not self.free:
            self.reset_at = time.monotonic() + self.cfg["wait"]

    def _follow(self, t, playable):
        now, d = time.monotonic(), self.start
        if d and self.active:
            if d["pos"] and norm(sub(t.pos, d["pos"])) < 150:        # the placement took effect
                d["pos"], d["touch"] = None, t.touch
            self._ball(d, t)
            if not d.get("contact") and not d["pos"] and t.touch != d["touch"]:
                d["contact"] = t.f
            begun = d.get("launched") or d.get("contact")
            # nothing recognised: place everything again anyway, no need to reach for the mouse
            if self.cfg["wait"] and begun and not d.get("done") and self.reset_at is None and t.f - begun > 13 * TPS:
                self.reset_at = now
        # never while you are flying or while the ball is still up
        if self.reset_at is not None and now >= self.reset_at and playable and t.air == GROUND and t.bpos[2] < 200:
            self.replace()

    def _ball(self, d, t):
        """The ball waits on the ground and only leaves when you get to it, at a speed based on yours."""
        la = d["launch"]
        if not la or d["pos"] or d.get("launched") or not self.launch_ball:
            return
        r, v = sub(t.bpos, t.pos), flat_norm(t.vel)
        n = flat_norm(r) or 1
        if t.air == GROUND and v > 300 and n < la["dist"]:
            k = max(la["min"], min(la["max"], la["k"] * v))
            self.launch_ball((r[0] / n * k, r[1] / n * k, la["vz"]))
            d["launched"] = t.f

    def replace(self):
        self.reset_at = None
        if not self.place or not self.active:
            return
        self.wd.clear()
        self.start = None
        if self.free:
            return
        m = setup(self.cfg)
        self.place(m)
        self.start = {"pos": m["pos"], "launch": m["launch"], "touch": self.prev.touch if self.prev else None}

    # -- commands from the page -----------------------------------------------------
    def command(self, c):
        a = c.get("action")
        with self.lock:
            if a == "start":
                self.active = True
                self.replace()
            elif a == "replace":
                self.replace()
            elif a == "set" and c.get("k") in SETTINGS:
                k, v = c["k"], c.get("v")
                if type(v) is type(SETTINGS[k][0]) and v in SETTINGS[k]:
                    self.cfg[k] = v
                    if k == "wait" and not v:
                        self.reset_at = None
                    if k == "speed" and self.set_speed:
                        self.set_speed(v / 100)
                    if k in ("ball", "wall"):
                        self.replace()
            elif a == "step" and type(c.get("i")) is int and 0 <= c["i"] <= len(STEPS):
                self.cfg |= {"step": c["i"], "hist": [], "back": 0}
            elif a == "feedback" and c.get("v") in ("right", "wrong", None):
                return {"ok": self.feedback(c.get("film"), c["v"])}
            elif a == "export":
                return self.export()
            elif a == "pick_key" and self.watcher:
                self.watcher.pick()
                return {"ok": True}
            elif a == "quit":
                threading.Timer(0.3, os._exit, (0,)).start()
            elif a == "relaunch" and self.relaunch:
                self.relaunch()
            self.save_cfg()
        self.send("state", self.state())
        return {"ok": True}

    def save_cfg(self):
        if not self.demo:
            (self.folder / "config.json").write_text(json.dumps(self.cfg, indent=2), encoding="utf-8")

    # -- saved attempts ---------------------------------------------------------------
    def _film(self, e, t):
        """Keep the positions of the attempt, to replay it in 3D."""
        f0, f1 = e.pop("bounds")
        mo, contacts = e.pop("moments"), e.pop("contacts")
        T = [x for x in self.raw if f0 <= x.f <= f1 + 6]
        if len(T) < 20:
            return
        f0 = T[0].f

        def ms(f):
            return round((f - f0) / TPS * 1000)
        film = {"t": [], "v": [], "a": [], "h": [], "b": [], "i": [], "dir": self.wd.dir,
                "moments": [{"t": ms(m["f"]), "name": m["name"], "text": m["text"]} for m in mo if m["f"] >= f0],
                "contacts": [{**c, "t": ms(c["f"])} for c in contacts]}
        film["focus"] = next((m["t"] for m in film["moments"] if m["name"] == e.get("focus")), None)
        last, keys = -99, {m["f"] for m in mo}
        for x in T:
            if x.f - last < 3 and x.f not in keys:
                continue
            last = x.f
            r = sub(x.bpos, x.pos)
            d = norm(r)
            film["t"].append(ms(x.f))
            film["v"].append([round(c) for c in x.pos])
            film["a"].append([round(c, 3) for c in x.fwd])
            film["h"].append([round(c, 3) for c in x.up])
            film["b"].append([round(c) for c in x.bpos])
            # gap m, closing km/h, car km/h, ball km/h, boost, boosting
            film["i"].append([round(d / 100, 2), round(dot(sub(x.vel, x.bvel), r) / max(1, d) * KMH, 1), round(norm(x.vel) * KMH),
                              round(norm(x.bvel) * KMH), round(x.boost), int(x.boosting)])
        name = time.strftime("%Y-%m-%d_%Hh%Mm%S_") + f"{self.n}"
        e["film"] = name
        if self.demo:
            self.memory[name] = {"trial": e, "film": film}
            for k in list(self.memory)[:-60]:
                del self.memory[k]
            return
        try:
            self.films.mkdir(parents=True, exist_ok=True)
            self._write(self.films / f"{name}.json.gz", {"trial": e, "film": film, "ticks": [pack(x) for x in T]})
            for old in sorted(self.films.glob("*.json.gz"))[:-MAX_TRIALS]:
                old.unlink()
        except OSError as err:
            print("[!] Attempt not saved:", err)

    @staticmethod
    def _write(p, d):
        tmp = p.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=5) as f:
            json.dump(d, f)
        tmp.replace(p)

    def _read(self, name):
        """The name comes from the page: letters, digits and dashes only."""
        if not isinstance(name, str) or not re.fullmatch(r"[\w-]{1,60}", name):
            return None
        if name in self.memory:
            return self.memory[name]
        try:
            with gzip.open(self.films / f"{name}.json.gz", "rt", encoding="utf-8") as f:
                d = json.load(f)
            return d if "trial" in d and "film" in d else None
        except (OSError, ValueError, EOFError):
            return None

    def film(self, name):
        d = self._read(name)
        return d and {"trial": d["trial"], "film": d["film"]}

    def archive(self):
        out = []
        names = list(self.memory)[::-1] if self.demo else [p.name.removesuffix(".json.gz") for p in sorted(self.films.glob("*.json.gz"), reverse=True)]
        for name in names[:120]:
            d = self._read(name)
            if d:
                out.append({"film": name, "date": name[:10]} | {k: d["trial"].get(k) for k in ("verdict", "title", "h", "feedback")})
        return out

    def feedback(self, name, v):
        """Your opinion on a verdict: "right", "wrong" or None."""
        d = self._read(name)
        if not d:
            return False
        d["trial"]["feedback"] = v
        if not self.demo:
            self._write(self.films / f"{name}.json.gz", d)
        for e in self.trials:
            if e.get("film") == name:
                e["feedback"] = v
        self.send("feedback", {"film": name, "v": v, "title": d["trial"]["title"]})
        return True

    def export(self):
        """Zip the attempts for sharing. No name, account, date or time goes in. Nothing is uploaded."""
        if self.demo:
            return {"error": "Demo attempts can't be exported."}
        out, votes = self.folder / "exports", Counter()
        out.mkdir(exist_ok=True)
        n = 1
        while (p := out / f"wall-dribble-trials-{n}.zip").exists():
            n += 1
        k = 0
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(self.films.glob("*.json.gz")):
                d = self._read(f.name.removesuffix(".json.gz"))
                if not d or "ticks" not in d:
                    continue
                k += 1
                votes[d["trial"].get("feedback") or "none"] += 1
                trial = {a: b for a, b in d["trial"].items() if a not in ("h", "film", "id")}
                z.writestr(f"trial_{k:03}.json", json.dumps({"trial": trial, "ticks": d["ticks"]}))
            z.writestr("info.json", json.dumps({"version": VERSION, "rank": self.cfg["rank"] or None, "trials": k, "feedback": votes,
                                                "tick_fields": FIELDS, "thresholds": self.wd.s}, indent=1))
        if not k:
            p.unlink()
            return {"error": "No saved attempts yet."}
        return {"file": f"exports/{p.name}", "n": k, "voted": k - votes["none"], "mb": round(p.stat().st_size / 1e6, 1)}

    def key_picked(self, code):
        """Answer from the key watcher. None = nothing was pressed in time."""
        with self.lock:
            if code:
                self.cfg["key"] = code
                self.save_cfg()
                buttons.beep()
        self.send("key", {"name": buttons.label(self.cfg["key"]), "ok": bool(code)})

    def key_pressed(self):
        with self.lock:
            if self.trials and self.feedback(self.trials[-1].get("film"), "wrong"):
                buttons.beep()


FIELDS = list(Tick.__slots__)


def pack(t):
    def r(v):
        return [round(c, 3) for c in v] if isinstance(v, tuple) else round(v, 4) if isinstance(v, float) else v
    return [r(getattr(t, c)) for c in FIELDS]


def unpack(row):
    return Tick(*[tuple(v) if isinstance(v, list) else v for v in row])


def setup(cfg):
    """Starting position of the car and ball. Blue team, opponent goal towards +y.

    "launch": the ball waits and only leaves when the car is closer than "dist".
    """
    v = cfg["ball"]
    rnd = random.uniform if v == "random" else lambda a, b: 0
    if v == "random":
        v = random.choice(("near", "far", "angled", "bounce", "rolling"))
    # wall on the +x side; heading = direction from the car to the ball, 90 = straight at the goal
    bx, by, heading, back = {"near": (2700, -1600, 25, 1500), "far": (1100, -2400, 25, 1500), "angled": (2900, -3000, 52, 1500),
                             "bounce": (2300, -1800, 25, 1900), "rolling": (2600, -1600, 22, 2300)}[v]
    by += rnd(-400, 400)
    heading += rnd(-7, 7)
    c = math.radians(heading)
    side = cfg["wall"] if cfg["wall"] != "both" else random.choice(("left", "right"))
    m = 1 if side == "left" else -1
    return {"pos": (m * (bx - back * math.cos(c)), by - back * math.sin(c), 17), "yaw": heading if m > 0 else 180 - heading,
            "bpos": (m * bx, by, 93), "launch": {"bounce": {"dist": 1100, "k": 0.75, "min": 500, "max": 1000, "vz": 560},
                                                 "rolling": {"dist": 950, "k": 1.25, "min": 1350, "max": 1800, "vz": 0}}.get(v)}


# ---------------------------------------------------------------------------------------
# Source 1: the game, through RLBot v5
# ---------------------------------------------------------------------------------------
class GameSource:
    def __init__(self, coach: Coach):
        self.c = coach
        self.man = None
        self.human = None
        self.index = 0
        self.last_packet = 0.0
        self.refill = 0.0
        self.again = threading.Event()
        coach.relaunch = self.again.set
        coach.place, coach.launch_ball, coach.set_speed = self.place, self.launch_ball, self.set_speed

    def match(self):
        from rlbot import flat
        return flat.MatchConfiguration(
            launcher={"epic": flat.Launcher.Epic, "steam": flat.Launcher.Steam}[self.c.cfg["launcher"]],
            game_map_upk="Stadium_P", game_mode=flat.GameMode.Soccar, player_configurations=[flat.PlayerConfiguration(flat.Human(), 0)],
            skip_replays=True, instant_start=True, enable_state_setting=True, existing_match_behavior=flat.ExistingMatchBehavior.Restart,
            enable_rendering=flat.DebugRendering.AlwaysOff, mutators=flat.MutatorSettings(match_length=flat.MatchLengthMutator.Unlimited))

    def loop(self):
        while True:
            try:
                self._session()
            except FileNotFoundError:
                self.c.status("error", "RLBot v5 isn't installed. Get it from rlbot.org, then click Relaunch.")
            except (ConnectionError, TimeoutError):
                self.c.status("error", "RLBot isn't answering. Close Rocket League, then click Relaunch.")
            except Exception as e:  # shown on the page, then we wait for Relaunch
                traceback.print_exc()
                self.c.status("error", f"{type(e).__name__}: {e}")
            self.close()
            self.again.wait()
            self.again.clear()

    def _session(self):
        from rlbot import flat
        from rlbot.managers import MatchManager
        self.c.status("wait", "Connecting to RLBot...")
        self.man = MatchManager()
        self.man.rlbot_interface.connection_timeout = 60
        self.man.rlbot_interface.packet_handlers.append(self._packet)
        self.man.rlbot_interface.match_config_handlers.append(self._config)
        self.man.ensure_server_started()
        self.man.connect(wants_match_communications=False, wants_ball_predictions=False, close_between_matches=False)
        self.man.rlbot_interface.start_match(self.match())
        self.c.status("wait", "RLBot is starting Rocket League (up to a minute)...")
        self.man.rlbot_interface.send_msg(flat.InitComplete())
        run = threading.Thread(target=self.man.rlbot_interface.run, daemon=True)
        run.start()
        began, self.last_packet = time.monotonic(), 0.0
        while run.is_alive() and not self.again.is_set():
            time.sleep(0.3)
            now = time.monotonic()
            if self.last_packet and now - self.last_packet > 4:
                self.c.status("wait", "Match paused or over.")
            elif not self.last_packet and now - began > 120:
                self.c.status("error", "The match didn't start. Close Rocket League completely and click Relaunch.")
        if not self.again.is_set():
            self.c.status("error", "Connection lost (game closed?). Click Relaunch.")

    def close(self):
        try:
            if self.man and self.man.rlbot_interface.socket:
                self.man.rlbot_interface.socket.close()
        except OSError:
            pass
        self.man = None

    def _config(self, cfg):
        for p in cfg.player_configurations:
            if type(p.variety).__name__ == "Human":
                self.human = p.player_id
                return

    def _packet(self, pk):
        try:
            self._handle(pk)
        except Exception:  # an error here would drop the RLBot connection
            traceback.print_exc()

    def _handle(self, pk):
        phase = type(pk.match_info.match_phase)
        if not pk.players or not pk.balls:
            return
        i = next((i for i, p in enumerate(pk.players) if p.player_id == self.human), None)
        if i is None:
            i = next((i for i, p in enumerate(pk.players) if not p.is_bot), None)
        if i is None:
            return
        c, self.index = self.c, i
        new = self.last_packet == 0.0
        self.last_packet = time.monotonic()
        ph = pk.match_info.match_phase
        playable = ph in (phase.Active, phase.Kickoff)
        p, b = pk.players[i], pk.balls[0].physics
        c.status("live", "Connected to the match")
        side = 1 if p.team == 0 else -1
        if side != c.wd.dir and not c.free:
            c.wd.dir = side
            c.wd.clear()
        if new:
            if c.cfg["speed"] != 100:
                self.set_speed(c.cfg["speed"] / 100)
            if c.active and not c.free:
                c.reset_at = time.monotonic() + 2.0
        if ph in (phase.Replay, phase.Paused, phase.Ended, phase.Inactive) or p.demolished_timeout >= 0:
            return
        q, li, to = p.physics, p.last_input, p.latest_touch
        fwd, _, up = axes(q.rotation.pitch, q.rotation.yaw, q.rotation.roll)

        def v(a):
            return a.x, a.y, a.z
        c.tick(Tick(pk.match_info.frame_num, v(q.location), v(q.velocity), fwd, up, p.boost, int(p.air_state), p.has_dodged, p.is_supersonic,
                    li.throttle, li.pitch, li.yaw, li.roll, li.jump, li.boost, li.handbrake, v(b.location), v(b.velocity),
                    to.game_seconds if to else None, v(to.normal) if to else (0, 0, 0), p.has_jumped, p.has_double_jumped), playable)
        # free play: boost refills on the ground
        now = time.monotonic()
        if (c.free or not c.active) and p.boost < 20 and playable and int(p.air_state) == GROUND and now - self.refill > 1:
            self.refill = now
            from rlbot import flat
            self._set(cars={i: flat.DesiredCarState(boost_amount=100.0)})

    def _set(self, **parts):
        if not self.man:
            return
        try:
            self.man.set_game_state_parts(**parts)
        except (OSError, AssertionError, AttributeError):
            self.c.status("error", "Connection lost. Click Relaunch.")

    def set_speed(self, v):
        """Slows the whole game down. Measures stay right: they count physics frames."""
        from rlbot import flat
        if self.last_packet:
            self._set(match_info=flat.DesiredMatchInfo(game_speed=float(v)))

    def launch_ball(self, vel):
        from rlbot import flat
        self._set(balls={0: flat.DesiredBallState(physics=flat.DesiredPhysics(velocity=flat.Vector3Partial(*map(float, vel))))})

    def place(self, m):
        from rlbot import flat
        if not self.last_packet:
            return

        def phys(pos, yaw=0.0):
            return flat.DesiredPhysics(location=flat.Vector3Partial(*map(float, pos)), velocity=flat.Vector3Partial(0.0, 0.0, 0.0),
                                       rotation=flat.RotatorPartial(0.0, math.radians(yaw), 0.0), angular_velocity=flat.Vector3Partial(0.0, 0.0, 0.0))
        self._set(balls={0: flat.DesiredBallState(physics=phys(m["bpos"]))},
                  cars={self.index: flat.DesiredCarState(physics=phys(m["pos"], m["yaw"]), boost_amount=100.0)})

# ---------------------------------------------------------------------------------------
# Source 2: simulated attempts
# ---------------------------------------------------------------------------------------
def demo_loop(c: Coach):
    with gzip.open(HERE / "demo.json.gz", "rt", encoding="utf-8") as f:
        clips = json.load(f)
    c.status("demo", "Demo: simulated attempts, not your game")
    base = 0
    while True:
        for clip in clips:
            c.wd.clear()
            ticks = [unpack(x) for x in clip]
            f0, t0 = ticks[0].f, time.monotonic()
            for t in ticks:
                t.f += base - f0
                late = t0 + (t.f - base) / TPS - time.monotonic()
                if late > 0.004:
                    time.sleep(late)
                c.tick(t)
            base = c.prev.f + 200
            time.sleep(12)


# ---------------------------------------------------------------------------------------
# Local web server
# ---------------------------------------------------------------------------------------
def server(c: Coach, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    fixed = {"/": ("interface.html", "text/html"), "/review.js": ("review.js", "text/javascript"), "/three.js": ("three.module.min.js", "text/javascript")}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _allowed(self):
            # this PC only, and only our own page
            o = self.headers.get("Origin")
            return self.headers.get("Host") in hosts and (o is None or o.removeprefix("http://") in hosts)

        def _reply(self, code, body, kind="application/json"):
            body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._allowed():
                return self._reply(403, {})
            if self.path in fixed:
                return self._reply(200, (HERE / fixed[self.path][0]).read_bytes(), fixed[self.path][1])
            if self.path == "/archive":
                return self._reply(200, c.archive())
            if self.path.startswith("/film/"):
                d = c.film(self.path[6:])
                return self._reply(200 if d else 404, d or {})
            if self.path != "/events":
                return self._reply(404, {})
            q: queue.Queue = queue.Queue(maxsize=400)
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                with c.lock:
                    state = json.dumps(c.state())
                    c.clients.add(q)
                self.wfile.write(f"event: state\ndata: {state}\n\n".encode())
                while q in c.clients:
                    try:
                        self.wfile.write(q.get(timeout=5))
                    except queue.Empty:
                        self.wfile.write(b": \n\n")
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                c.clients.discard(q)

        def do_POST(self):
            body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 10000))
            if not self._allowed() or self.path != "/cmd":
                return self._reply(403, {})
            try:
                self._reply(200, c.command(json.loads(body)))
            except (ValueError, AttributeError, TypeError) as e:
                self._reply(400, {"error": str(e)})

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        # otherwise Windows lets two programs listen on the same address without an error
        allow_reuse_address = os.name != "nt"

        def server_bind(self):
            if os.name == "nt":
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    return Server(("127.0.0.1", port), H)


def open_server(c, port):
    """If an older coach is still running, stop it and take over."""
    try:
        return server(c, port)
    except OSError:
        print("A coach is already running: closing it and taking over.")
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/cmd", b'{"action":"quit"}'), timeout=3).read()
    except OSError:
        pass
    for _ in range(20):
        time.sleep(0.3)
        try:
            return server(c, port)
        except OSError:
            continue
    sys.exit(f"Port {port} is still in use. Close the other coach windows and try again.")


def main():
    ap = argparse.ArgumentParser(description="Wall Dribble Coach")
    ap.add_argument("--demo", action="store_true", help="simulated attempts, without the game")
    ap.add_argument("--review", action="store_true", help="look at saved attempts, without the game")
    ap.add_argument("--port", type=int)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if sys.version_info < (3, 11):
        sys.exit("Python 3.11 or newer is required.")
    c = Coach(demo=a.demo, review=a.review)
    if a.review:
        c.status("review", "Reviewing saved attempts, the game isn't running")
    elif not a.demo:
        try:
            import rlbot.managers  # noqa: F401
        except ImportError:
            sys.exit("The RLBot library is missing: run install.bat first.")
        while c.cfg["launcher"] not in ("epic", "steam"):
            c.cfg["launcher"] = {"1": "epic", "2": "steam"}.get(input("Where is Rocket League installed? 1 = Epic Games, 2 = Steam: ").strip())
        c.save_cfg()
        c.watcher = buttons.Watcher(c.cfg["key"], c.key_pressed, c.key_picked)
        c.watcher.start()
    port = a.port or (PORT_DEMO if a.demo else PORT_REVIEW if a.review else PORT)
    s = open_server(c, port)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    print(f"Page: {url}\nKeep this window open. Ctrl+C to stop.")
    if not a.no_browser:
        webbrowser.open(url)
    if not a.review:
        threading.Thread(target=(lambda: demo_loop(c)) if a.demo else GameSource(c).loop, daemon=True).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        os._exit(0)


if __name__ == "__main__":
    main()
