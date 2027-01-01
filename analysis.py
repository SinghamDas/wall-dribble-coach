"""Wall air dribble analysis. No dependencies and no connection to the game.

Feed it one Tick per physics frame (120 per second); it returns a dict per judged attempt.
Units: 100 game units = 1 metre, units/s * 0.036 = km/h. Targets live in thresholds.json.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

TPS = 120.0
KMH = 0.036
GOAL_Y = 5120
POST_X, BAR_Z = 893, 642          # goal mouth
GROUND, JUMP, DOUBLE, DODGE, AIR = range(5)

# Set from 119 attempts by a Champion player (68 goals), checked against about 400 attempts by a Platinum player.
# One good player is not everyone: more data can still move these.
THRESHOLDS = {
    "ground_hit_max_kmh": 38,       # faster than this on the ground = you shot it instead of pushing it
    "height_good_m": 7, "height_min_m": 4.5,
    "offset_max_m": 0.8,            # sideways distance between ball and car nose
    "nose_good_deg": [60, 73], "nose_max_deg": 80,
    "touch_good_kmh": [15, 22], "touch_max_kmh": 25,
    "climb_good_kmh": 40, "climb_min_kmh": 25,     # how fast the ball rises after the first touch
    "catch_good_s": 1.9, "catch_max_s": 2.1,
    "under_good_deg": 45, "under_min_deg": 40,
    "close_good_kmh": 21, "close_max_kmh": 28,
    "aim_max_deg": 20,
    "forward_good_kmh": [28, 40],   # ball speed towards the goal after the first touch: too little costs boost later
    "space_good_m": [3, 4.5],       # room between car and ball between two touches
}


def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def norm(a): return math.sqrt(dot(a, a))
def flat_norm(a): return math.hypot(a[0], a[1])
def clamp(x, a, b): return max(a, min(b, x))


def axes(pitch, yaw, roll):
    """Game rotation -> (forward, right, up)."""
    cp, sp, cy, sy, cr, sr = (math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw), math.cos(roll), math.sin(roll))
    return ((cp * cy, cp * sy, sp),
            (cy * sp * sr - cr * sy, sy * sp * sr + cr * cy, -cp * sr),
            (-cr * cy * sp - sr * sy, -cr * sy * sp + sr * cy, cp * cr))


@dataclass(slots=True)
class Tick:
    f: int                          # physics frame number
    pos: tuple
    vel: tuple
    fwd: tuple
    up: tuple
    boost: float
    air: int                        # GROUND, JUMP, DOUBLE, DODGE, AIR
    dodged: bool
    supersonic: bool
    throttle: float
    pitch: float
    yaw: float
    roll: float
    jump: bool
    boosting: bool
    handbrake: bool
    bpos: tuple
    bvel: tuple
    touch: float | None = None      # time of the last ball touch (a change = a new touch)
    t_normal: tuple = (0, 0, 0)
    has_jumped: bool = False
    has_double: bool = False
    on_ball: bool = False           # wheels resting on the ball in mid-air


def grade(val, good, ok, mode="max"):
    """max: small is good. min: large is good. range: inside [a, b] is good."""
    if val is None:
        return "info"
    if mode == "max":
        return "good" if val <= good else "mid" if val <= ok else "bad"
    if mode == "min":
        return "good" if val >= good else "mid" if val >= ok else "bad"
    return "good" if good[0] <= val <= good[1] else "mid" if ok[0] <= val <= ok[1] else "bad"


def measure(key, name, val, unit, status, target="", dec=0, scale=None, zone=None):
    """scale = [min, max] of the gauge, zone = [min, max] of its green part."""
    return {"key": key, "name": name, "val": None if val is None else round(val, dec), "unit": unit,
            "status": status, "target": target, "scale": scale, "zone": zone}


def on_wall(t):
    return t.air == GROUND and t.up[2] < 0.7 and t.pos[2] > 120


class WallDribble:
    """Push the ball up the wall, jump off, carry it to the goal without it touching the ground."""

    def __init__(self, thresholds=None):
        self.s = {**THRESHOLDS, **(thresholds or {})}
        self.dir = 1                # opponent goal towards +y (blue team) or -y
        self.free = False           # free play: stay silent unless it is a real take-off with the ball
        self.clear()

    def clear(self):
        self.prev = None
        self.boost_f = -10**9       # last frame with boost on
        self.m = None               # attempt in progress
        self.end_f = -10**9         # frame of the last verdict

    def tick(self, t):
        p = self.prev
        if t.air == GROUND and t.pos[2] > 200 and abs(t.pos[0]) < 3700 and abs(t.pos[1]) < 4700 \
                and norm(sub(t.bpos, t.pos)) < 260:
            t.air, t.on_ball = AIR, True          # sitting on the ball, not on the field
        if p is not None:
            dt = t.f - p.f
            if dt <= 0:
                return []
            if dt > 60 or norm(sub(t.pos, p.pos)) > 60 + 2600 * dt / TPS:      # teleport or gap in the data
                self.clear()
                p = None
        self.prev = t
        return [] if p is None else self._step(p, t)

    def _step(self, p, t):
        m = self.m
        if p.boosting:
            self.boost_f = p.f
        touched = t.touch is not None and t.touch != p.touch
        if m is None:
            if t.f - self.end_f < 2.5 * TPS:      # the ball coming back down is not a new attempt
                return []
            if (touched and t.bpos[2] < 400) or (abs(t.bpos[0]) > 3850 and t.bpos[2] > 180):
                self.m = {"f0": t.f, "zmax": 0, "wall": None, "off": None, "t": [], "min": (1e9, t), "followed": False,
                          "flight": [], "cross": None, "empty": None, "side": 1 if t.bpos[0] > 0 else -1}
                if touched:
                    self.m["t"].append(self._contact(p, t, False))
            return []
        for x in m["t"][-1:]:                     # where the ball goes right after the hit
            if x["aim1"] is None and t.f - x["end"] >= 6:
                x["after"] = (t.bpos, t.bvel)
                self._orient(x)
        m["zmax"] = max(m["zmax"], t.bpos[2])
        if m["wall"] is None and abs(t.bpos[0]) > 3850 and t.bpos[2] > 180:
            m["wall"] = t
        m["followed"] = m["followed"] or on_wall(t)
        aerial = [x for x in m["t"] if x["air"]]
        if on_wall(p) and t.air != GROUND and not aerial:
            m["off"], m["min"], m["flight"] = p, (1e9, t), []
            if self.free and abs(t.bvel[1]) > 200:             # the goal you aim at is where the ball is heading
                self.dir = 1 if t.bvel[1] > 0 else -1
                for x in m["t"]:
                    self._orient(x)
        d = norm(sub(t.bpos, t.pos))
        if p.bpos[1] * self.dir <= 4900 < t.bpos[1] * self.dir:           # the ball gets to the back wall
            m["cross"] = (t.f, t.bpos)
        if m["off"]:
            if m["empty"] is None and t.boost < 1:
                m["empty"] = t.f
            m["flight"].append((t.f, d / 100, t.boosting))
            if d < m["min"][0]:
                m["min"] = (d, t)
        if touched:
            last = m["t"][-1]["end"] if m["t"] else -10**9
            # the jump contact (on the wall or just after), or a real second touch in the air
            air = m["off"] is not None and t.air != GROUND and t.f - m["off"].f > 30 and t.f - last > 20
            if air or m["off"] is None or not aerial:
                if not m["t"] or air or t.f - last > 8:
                    m["t"].append(self._contact(p, t, air))
            m["t"][-1]["end"] = t.f
        aerial = [x for x in m["t"] if x["air"]]
        goal = t.bpos[1] * self.dir > 5010 and abs(t.bpos[0]) < 800 and t.bpos[2] < 560 and t.bvel[1] * self.dir > 0
        down = t.bpos[2] < 110 and m["wall"] is not None and t.f - m["wall"].f > 30
        missed = m["wall"] is None and t.f - m["f0"] > 5 * TPS
        bounced = m["wall"] is None and abs(p.bpos[0]) > 3700 > abs(t.bpos[0]) and t.bvel[0] * t.bpos[0] < 0
        if not (goal or down or missed or bounced or t.f - m["f0"] > 14 * TPS):
            return []
        self.m = None
        if self.free and not (m["off"] and any(not x["air"] and x["f"] > m["off"].f - 60 for x in m["t"])):
            return []
        self.end_f = t.f
        if missed and m["zmax"] < 180 and abs(t.bpos[0]) < 3000:
            return []                             # just a touch on the ground
        return [self._judge(m, t, goal and bool(aerial), aerial)]

    def _aim(self, side, pos, v):
        """Angle between a direction and the goal, seen from above. 0 = on target, + = towards the starting wall."""
        g = (-pos[0], GOAL_Y * self.dir - pos[1])
        return math.degrees(math.atan2(v[0] * g[1] - v[1] * g[0], v[0] * g[0] + v[1] * g[1])) * self.dir * side

    def _contact(self, p, t, air):
        """State just before the hit. angle: 90 = right under the ball, 0 = behind it, negative = from above."""
        r = sub(p.bpos, p.pos)
        d = max(1, norm(r))
        x = {"f": t.f, "end": t.f, "air": air, "closing": dot(sub(p.vel, p.bvel), r) / d * KMH,
             "angle": math.degrees(math.asin(clamp(r[2] / d, -1, 1))), "vz": p.bvel[2] * KMH, "dir": tuple(-c / d for c in r),
             "bpos": p.bpos, "side": dot(r, cross(p.up, p.fwd)), "fwd": p.fwd, "bvel": p.bvel, "after": None, "aim1": None,
             "boosting": p.f - self.boost_f <= 12, "boost": p.boost}
        self._orient(x)
        return x

    def _orient(self, x):
        """Everything that depends on which goal you aim at."""
        side = self.m["side"] if self.m else (1 if x["bpos"][0] > 0 else -1)
        x["nose"] = math.degrees(math.atan2(x["fwd"][2], x["fwd"][1] * self.dir))
        x["aim0"] = self._aim(side, x["bpos"], x["bvel"])
        if x["after"]:
            x["aim1"] = self._aim(side, *x["after"])

    def _judge(self, m, t, goal, air):
        s, off, measures, moments, contacts = self.s, m["off"], [], [], []
        zmax = m["zmax"] / 100
        ground = [x for x in m["t"] if not x["air"]]
        f0 = max(m["f0"], (off.f if off else t.f) - 180)

        def done(verdict, title, advice, steps=None, compare=None):
            return {"verdict": verdict, "title": title, "advice": advice, "measures": measures, "steps": steps, "compare": compare,
                    "bounds": [f0, t.f], "moments": moments, "contacts": contacts}

        # before the jump: the setup failed, nothing else can be judged
        if m["wall"] is None or zmax < s["height_min_m"]:
            hit = max(0, ground[0]["closing"]) if ground else None
            if hit is not None and hit > s["ground_hit_max_kmh"]:
                return done("fail", "You hit the ball too hard on the ground", "Arrive slowly, then push it to the wall.",
                            compare=[f"{hit:.0f} km/h", "25 km/h"])
            return done("fail", "The ball doesn't get high enough", "Keep it on your nose and accelerate up to the wall.",
                        compare=[f"{zmax:.0f} m", f"{s['height_good_m']} m"])
        if off is None:
            return done("fail", *(("You didn't jump", "Jump as you touch it.") if m["followed"] else
                                  ("You didn't follow the ball", "Drive up the wall right behind it.")))

        # 1. the contact you jump from
        c1 = next((x for x in reversed(ground) if x["f"] > off.f - 60), None)
        speed = max(0, c1["closing"]) if c1 else None
        climb = c1["after"][1][2] * KMH if c1 and c1["after"] else None
        # 2. the first touch in the air
        a = air[0] if air else None
        delay = (a["f"] - (c1["f"] if c1 else off.f)) / TPS if a else None
        b = next((x for x in m["flight"] if x[0] > off.f + 6 and x[2]), None)
        wait = (b[0] - off.f) / TPS if b else None
        gap = max((x[1] for x in m["flight"] if a is None or x[0] <= a["f"]), default=0)
        if c1:
            lo, hi = s["touch_good_kmh"]
            measures += [
                measure("height", "Height of the first touch on the wall", c1["bpos"][2] / 20.44, "%", "info", "14 to 20% (Champion)",
                        scale=[0, 100], zone=[14, 20]),
                measure("offset", "Ball off the centre of your nose", abs(c1["side"]) / 100, "m",
                        grade(round(abs(c1["side"]) / 100, 1), 0.5, s["offset_max_m"]), f"under {s['offset_max_m']} m", 1, [0, 1.3], [0, s["offset_max_m"]]),
                measure("nose", "Nose angle on the wall", c1["nose"], "°", grade(c1["nose"], s["nose_good_deg"], [40, s["nose_max_deg"]], "range"),
                        "{} to {}°".format(*s["nose_good_deg"]), scale=[0, 110], zone=s["nose_good_deg"]),
                measure("climb", "How fast the ball climbs after the touch", climb, "km/h", grade(climb, s["climb_good_kmh"], 30, "min"),
                        f"{s['climb_good_kmh']} km/h or more", scale=[0, 60], zone=[s["climb_good_kmh"], 60]),
                measure("touch", "How much faster than the ball you hit it", speed, "km/h", grade(round(speed), [lo, hi], [lo - 10, hi + 3], "range"),
                        f"{lo} to {hi} km/h", scale=[0, 50], zone=[lo, hi])]
        measures += [
            measure("wait", "Delay before you boost", wait, "s", "bad" if wait is None else grade(wait, 0.6, 0.8), "under 0.6 s", 1, [0, 2], [0, 0.6]),
            measure("gap", "Largest gap before the second touch", gap, "m", grade(gap, 5, 6.5), "under 5 m", 1, [1, 14], [1, 5])]
        if a:
            measures += [
                measure("catch", "Time to reach it again", delay, "s", grade(delay, s["catch_good_s"], s["catch_max_s"]),
                        f"under {s['catch_good_s']} s", 1, [0, 4], [0, s["catch_good_s"]]),
                measure("under", "Angle under the ball", a["angle"], "°", grade(a["angle"], s["under_good_deg"], s["under_min_deg"], "min"),
                        f"{s['under_good_deg']}° or more", scale=[-30, 90], zone=[s["under_good_deg"], 90]),
                measure("closing", "Closing speed on the second touch", max(0, a["closing"]), "km/h",
                        grade(a["closing"], s["close_good_kmh"], s["close_max_kmh"]), f"under {s['close_good_kmh']} km/h",
                        scale=[0, 60], zone=[0, s["close_good_kmh"]])]
        # direction of the ball after the last touch that counts
        def on_target(x):
            """Within the limit, or heading between the posts (close to the goal, angles mean little)."""
            (px, py, _), (vx, vy, _) = x["after"]
            left = GOAL_Y * self.dir - py
            return abs(x["aim1"]) <= s["aim_max_deg"] or (left * vy > 0 and abs(px + vx / vy * left) < 900)

        # once the ball is at the back wall, its direction is just a bounce
        seq = [x for x in ([c1] if c1 else []) + air if x["aim1"] is not None and x["after"][0][1] * self.dir < 4900]
        out = self._outcome(m, t, goal, a) if a else None
        if c1 and c1["after"]:
            fw = c1["after"][1][1] * self.dir * KMH
            lo_f, hi_f = s["forward_good_kmh"]
            measures.append(measure("forward", "Ball speed towards the goal after the first touch", fw, "km/h",
                                    grade(round(fw), [lo_f, hi_f], [lo_f - 8, hi_f + 8], "range"), f"{lo_f} to {hi_f} km/h", scale=[0, 60], zone=[lo_f, hi_f]))
        if len(air) > 1:
            space = max(x[1] for x in m["flight"] if a["f"] < x[0] <= air[-1]["f"])
            lo_s, hi_s = s["space_good_m"]
            measures.append(measure("space", "Room you leave between two touches", space, "m", grade(round(space, 1), [lo_s, hi_s], [2, 6], "range"),
                                    f"{lo_s} to {hi_s} m", 1, [1, 8], [lo_s, hi_s]))
        measures.append(measure("boost", "Boost left when you jump", off.boost, "", "info", "about 80 (Champion)", scale=[0, 100], zone=[70, 100]))
        if air:
            measures.append(measure("boost_last", "Boost left on your last touch", air[-1]["boost"], "", "info"))
        aim, limit = (seq[-1]["aim1"] if seq else None), s["aim_max_deg"]
        if aim is not None:
            measures.append(measure("aim", "Ball direction, away from the goal", abs(aim), "°", "good" if on_target(seq[-1]) else grade(abs(aim), 12, limit), f"under {limit}°",
                                    scale=[0, 90], zone=[0, limit]))
        measures.append(measure("touches", "Touches in the air", len(air), "", "info"))

        # moments to show in the replay
        if c1:
            moments.append({"f": c1["f"] - 1, "name": "Touch", "text": f"You arrive {speed:.0f} km/h faster than the ball."})
        if b and wait > 0.7:
            moments.append({"f": b[0], "name": "Boost", "text": f"You boost {wait:.1f} s after the jump. The ball is already {b[1]:.0f} m away."})
        fixes = 0
        for n, x in enumerate(air):
            ok = x["angle"] >= (s["under_min_deg"] if x["vz"] < 0 else 10)
            fixed = x["aim1"] is not None and abs(x["aim0"]) > limit and abs(x["aim1"]) < abs(x["aim0"]) - 5
            fixes += fixed
            kept = n + 1 < len(air) or goal         # it worked: whatever the angle, it isn't a mistake
            moments.append({"f": x["f"] - 1, "name": f"Touch {n + 2}",
                            "text": (f"Good correction: from {abs(x['aim0']):.0f}° to {abs(x['aim1']):.0f}° off the goal." if fixed else
                                     "Good contact, it stays up." if ok else "Not from underneath, but you keep it going." if kept else
                                     "You hit it from above: it drops." if x["angle"] < -10 else
                                     "You hit it from behind: it shoots forward instead of staying up.")})
            g = math.atan2(GOAL_Y * self.dir - x["bpos"][1], -x["bpos"][0]) - math.radians(clamp(-x["aim0"], -45, 45)) * self.dir * m["side"]
            contacts.append({"f": x["f"], "you": [round(c, 3) for c in x["dir"]], "ok": ok or kept,
                             "aim": [round(-0.5 * math.cos(g), 3), round(-0.5 * math.sin(g), 3), -0.866]})
        if a and m["empty"] and m["empty"] < t.f - 30 and not goal:
            moments.append({"f": m["empty"], "name": "Boost empty", "text": f"Out of boost {(m['empty'] - off.f) / TPS:.1f} s after the jump."})
        if out and not goal:
            moments.append({"f": out["f"], "name": "Result", "text": out["text"]})
            moments.sort(key=lambda q: q["f"])
        if not a:
            d, q = m["min"]
            moments.append({"f": q.f, "name": "Closest", "text": f"You pass {max(0, d - 150) / 100:.0f} m from the ball."})

        # one step = one simple verdict. "severe": bad enough to make the later steps meaningless
        hard = speed is not None and round(speed) > s["touch_max_kmh"]     # as displayed
        corner = c1 is not None and round(abs(c1["side"]) / 100, 1) > s["offset_max_m"]     # as displayed
        steep = c1 is not None and c1["nose"] > s["nose_max_deg"]
        slow = climb is not None and climb < s["climb_min_kmh"]
        clean = c1 is not None and not (hard or corner or steep or slow)
        fast = a is not None and (delay <= s["catch_max_s"] or a["vz"] > -12)
        # a ball that is still rising doesn't need as much lift
        steep_enough = a is not None and a["angle"] >= (s["under_min_deg"] if a["vz"] < 0 else 10)
        under = steep_enough and a["closing"] <= s["close_max_kmh"]
        aimed = a is not None and aim is not None and on_target(seq[-1])
        if out and out["kind"] in ("over", "in"):  # where the ball really went beats the angle
            aimed = True
        elif out and out["kind"] == "wide":
            aimed = False
        fault = None                              # the touch after which the ball never came back on target
        for x in reversed(seq if not aimed else []):
            if on_target(x):
                break
            fault = x
        scored = goal and len(air) >= 2
        method = [clean, fast, under]             # before looking at what came of it
        if scored:                                # a goal beats the method
            clean = fast = under = aimed = True
        carried = scored or (len(air) >= 3 and aimed)
        lo, hi = s["touch_good_kmh"]
        if c1 is None and a and (a["f"] - off.f) / TPS < 0.8:
            p1 = ("You jump before you touch it", "Touch the ball first, then jump.", [f"jump {(a['f'] - off.f) / TPS:.1f} s early", "touch, then jump"])
        elif c1 is None:
            p1 = ("You lost it before jumping", "Keep it on your nose through the curve of the wall.", [f"{norm(sub(off.bpos, off.pos)) / 100:.0f} m away", "2 m"])
        elif corner and not hard:
            p1 = ("You hit it with the corner of the car", "Get the ball on the middle of your nose before the touch.", [f"{abs(c1['side']) / 100:.1f} m off", "centred"])
        elif steep and not hard:
            p1 = ("Your nose is too vertical", "Tilt your nose slightly towards the goal so you travel with the ball.", [f"{c1['nose']:.0f}°", "{} to {}°".format(*s["nose_good_deg"])])
        elif slow and not hard:
            p1 = ("The ball climbs too slowly", "Reach the wall faster and touch the ball low, just after the curve.", [f"{climb:.0f} km/h", f"{s['climb_good_kmh']} km/h"])
        else:
            p1 = ("You hit it too hard", "Release boost earlier, well before the touch." if c1["boosting"] else
                  "Boost is already off: arrive a little slower.", [f"{speed:.0f} km/h", f"{lo} to {hi} km/h"])
        if a is None:
            p4 = ("No second touch to judge", "Reach the ball first.")
        elif fault is c1 and fault:
            p4 = (("It runs along the wall", "Point your nose slightly higher on the first touch.") if fault["aim1"] > 0 else
                  ("It drifts too far inside", "Point your nose slightly more towards the goal on the first touch."))
        else:
            p4 = (("You push it back to the wall", "Get between the ball and the wall, then push towards the goal.") if (fault or {"aim1": 1})["aim1"] > 0 else
                  ("You push it too far inside", "Stay on the midfield side, then push towards the goal."))
        aim_cmp = None if aim is None or a is None else [f"{abs(aim):.0f}° off", f"under {limit}°"]
        n_t = f"{len(air)} touch{'es' if len(air) != 1 else ''}"
        steps = [
            {"key": "touch", "ok": clean, "severe": not clean and (c1 is None or corner or steep or slow or speed > s["touch_max_kmh"] + 8), "moment": "Touch",
             "title": "Clean touch" if clean else p1[0], "advice": p1[1], "compare": ([f"{speed:.0f} km/h", ""] if speed is not None else None) if clean else p1[2]},
            {"key": "catch", "ok": fast, "severe": a is None, "moment": "Boost" if wait and wait > 0.7 else "Touch 2" if a else "Closest",
             "title": "Caught in time" if fast else "You don't reach it" if a is None else "You reach it too late",
             "advice": "Boost as soon as you leave the wall, even while air rolling." if wait is None or wait > 0.7 else "Aim ahead of the ball, where it is going.",
             "compare": [f"{delay:.1f} s", f"{s['catch_good_s']} s"] if a else [f"boost at {wait:.1f} s", "0.5 s"] if wait is not None else ["no boost", "right away"]},
            {"key": "under", "ok": under, "severe": False, "moment": "Touch 2" if a else "Closest",
             "title": "Good contact underneath" if under else "You arrive too fast" if steep_enough else
             "You hit it from above" if a and a["angle"] < -10 else "You push it from behind",
             "advice": "Release boost as soon as it gets close." if steep_enough else "Drop under the ball, then lift your nose into it.",
             "compare": None if not a else [f"{a['closing']:.0f} km/h", f"{s['close_good_kmh']} km/h"] if steep_enough and not under
             else [f"{a['angle']:.0f}°", f"{s['under_good_deg']}°"]},
            {"key": "aim", "ok": aimed, "severe": False, "moment": "Touch" if fault is c1 or not fault else f"Touch {next(i for i, x in enumerate(air) if x is fault) + 2}",
             "title": "Right direction" if aimed else p4[0], "advice": p4[1], "compare": aim_cmp},
            # three touches in the wrong direction are not a carry
            {"key": "touches" if len(air) < 3 else "aim", "ok": carried, "severe": False, "moment": f"Touch {len(air) + 1}" if air else "Closest",
             "title": "You carry it" if carried else "One more touch needed" if len(air) == 2 else "More touches needed" if len(air) < 2 else p4[0],
             "advice": p4[1] if len(air) >= 3 and not carried else "Tap boost after each touch and stay underneath.",
             "compare": aim_cmp if len(air) >= 3 and not carried else [n_t, "3 touches"]}]
        # Judge the whole attempt: a flaw only counts if you didn't recover from it.
        recovered = [k["title"] for k, ok, saved in zip(self._flaws(p1), method, (a is not None, len(air) >= 2, len(air) >= 2))
                     if not ok and saved]
        extra = {"recovered": [] if goal else recovered, "fixes": fixes, "outcome": out and {k: out[k] for k in ("kind", "miss", "text")}}
        if scored:
            return done("success", f"Goal! {n_t} in the air", "Carried from the wall into the net.", steps) | extra | {"root": None}
        if a is None:
            root, k = (0, steps[0]) if not clean else (1, steps[1])
        elif out["kind"] == "wide":
            root, k = 3, {**steps[3], "title": f"It goes {out['miss']:.0f} m wide", "compare": [f"{out['miss']:.0f} m wide", "between the posts"],
                          "advice": p4[1] if fault else "Straighten it with your last touch."}
        elif out["kind"] == "over":
            root, k = 4, {"title": f"It goes {max(1, out['miss']):.0f} m over the bar", "key": "height", "moment": f"Touch {len(air) + 1}",
                          "advice": "Take your last touch a little later, or push it more forward than up.",
                          "compare": [f"{out['z']:.1f} m high", f"under {BAR_Z / 100:.1f} m"]}
        elif out["kind"] == "short" and out["side"] > max(5, out["miss"]) and not aimed:
            root, k = 3, steps[3]                 # the direction costs more than the distance
        elif len(air) == 1 and not fast and not goal:
            root, k = 1, steps[1]
        elif out["kind"] == "in":
            root, k = 4, {"title": "It only just rolls in", "key": "power", "moment": f"Touch {len(air) + 1}",
                          "advice": "A defender would have time to clear it. Take your last touch closer to the goal.", "compare": None}
        elif out["kind"] == "short":
            root, k = 4, self._short(m, off, c1, air, out)
        elif goal:
            root, k = 4, {"title": "Goal, with a single touch", "advice": "Good. Now keep it for a second touch.", "compare": [n_t, "3 touches"], "moment": "Touch 2", "key": "touches"}
        k = {"key": k["key"], "title": k["title"], "advice": k["advice"], "compare": k["compare"], "moment": k["moment"]}
        return done("close" if len(air) >= 2 or goal else "fail", k["title"], k["advice"], steps, k["compare"]) | extra | {"root": [root, k]}

    def _outcome(self, m, t, goal, a):
        """What the ball did in the end, in metres. "side" = how far from the posts it was heading."""
        x, y, z = t.bpos
        if goal:
            return {"kind": "goal", "miss": 0, "side": 0, "z": z / 100, "f": t.f, "text": "Goal."}
        c = m["cross"]
        if c and c[0] > a["f"]:
            cx, cz = abs(c[1][0]), c[1][2]
            if cx > POST_X - 60:
                w = max(1, (cx - POST_X + 90) / 100)
                return {"kind": "wide", "miss": w, "side": w, "z": cz / 100, "f": c[0], "text": f"The ball hits the back wall {w:.0f} m wide of the goal."}
            if cz > BAR_Z - 60:
                h = max(0.5, (cz - BAR_Z + 90) / 100)
                return {"kind": "over", "miss": h, "side": 0, "z": cz / 100, "f": c[0], "text": f"The ball goes {max(1, h):.0f} m over the bar."}
        left, vy = GOAL_Y - y * self.dir, t.bvel[1] * self.dir
        line = abs(x + t.bvel[0] / vy * left) if vy > 100 else 9999
        side = max(0, (line - POST_X) / 100)
        if left < 500 and not side:
            return {"kind": "in", "miss": left / 100, "side": 0, "z": 1, "f": t.f, "text": "The ball lands just before the line and rolls in."}
        return {"kind": "short", "miss": left / 100, "side": side, "z": 1, "f": t.f, "text": f"The ball lands {left / 100:.0f} m short of the goal."}

    def _short(self, m, off, c1, air, out):
        """Why the ball fell short: no boost left, or boost left but no further touch."""
        s, last, name = self.s, air[-1], f"Touch {len(air) + 1}"
        k = {"title": f"It lands {out['miss']:.0f} m short", "key": "power", "moment": name}
        lo, hi = s["forward_good_kmh"]
        fw = c1["after"][1][1] * self.dir * KMH if c1 and c1["after"] else None
        if last["boost"] < 15:
            when = f" {(m['empty'] - off.f) / TPS:.1f} s after the jump" if m["empty"] else ""
            if off.boost < 60:
                return k | {"advice": f"You jump with only {off.boost:.0f} boost. Save more on the way to the wall.", "compare": [f"{off.boost:.0f} boost", "about 80"]}
            if fw is not None and round(fw) < lo:
                return k | {"advice": f"Boost runs out{when}. Push it more towards the goal on the wall: you'll need less boost to get there.",
                            "compare": [f"{fw:.0f} km/h forward", f"{lo} to {hi} km/h"], "moment": "Touch"}
            return k | {"advice": f"Boost runs out{when}. Use shorter taps, and keep some for the last touch.",
                        "compare": [f"{last['boost']:.0f} boost on the last touch", "15 or more"]}
        up, gentle = last["angle"] >= (s["under_min_deg"] if last["vz"] < 0 else 10), last["closing"] <= s["close_max_kmh"]
        left = f"You still had {last['boost']:.0f} boost. "
        if not up:
            return k | {"advice": left + "You hit it from " + ("above" if last["angle"] < -10 else "behind") + ": drop under the ball, then lift your nose into it.",
                        "compare": [f"{last['angle']:.0f}°", f"{s['under_good_deg']}°"]}
        if not gentle:
            return k | {"advice": left + "Your last touch was too hard to follow: release boost as the ball gets close.",
                        "compare": [f"{last['closing']:.0f} km/h", f"{s['close_good_kmh']} km/h"]}
        return k | {"advice": left + "Boost right after that touch and get back under it.", "compare": [f"{len(air)} touch{'es' if len(air) > 1 else ''}", "one more"]}

    @staticmethod
    def _flaws(p1):
        """Titles of the first three steps as flaws, even when a goal made them count as done."""
        return [{"title": {"You hit it too hard": "first touch too hard", "You hit it with the corner of the car": "corner contact",
                           "Your nose is too vertical": "nose too vertical", "The ball climbs too slowly": "ball climbing slowly"}.get(p1[0], "ball lost on the wall")},
                {"title": "late to the second touch"}, {"title": "second touch not from underneath"}]
