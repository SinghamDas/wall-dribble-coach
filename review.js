// 3D review: replays an attempt, stops on the key moments and shows gaps and speeds.
import * as T from "/three.js";

const C = {bg: 0x10201b, ground: 0x1b3a2f, line: 0x3d6354, you: 0xff9d42, ball: 0xeef4ef, good: 0x7bd88f, mid: 0xf5c451, bad: 0xff7a66};
const V = p => new T.Vector3(p[0], p[2], p[1]);          // game axes -> three.js axes
const num1 = (v, d = 1) => v.toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d});
const gapColour = d => d <= 3 ? C.good : d <= 4.5 ? C.mid : C.bad;
const hex = c => "#" + c.toString(16).padStart(6, "0");

function field() {
  const g = new T.Group(), L = 5120, X = 4096, H = 2044, R = 256, n = 10, outline = [];
  outline.push([-X + R, 0]);
  for (let i = 1; i <= n; i++) { const a = i / n * Math.PI / 2; outline.push([-X + R - R * Math.sin(a), R - R * Math.cos(a)]); }
  outline.push([-X, H]);
  const mat = new T.MeshLambertMaterial({color: C.ground, side: T.DoubleSide});
  const ground = new T.Mesh(new T.PlaneGeometry(2 * (X - R), 2 * L), mat); ground.rotation.x = -Math.PI / 2; g.add(ground);
  const lines = [], seg = (a, b) => lines.push(...a, ...b);
  for (const s of [1, -1]) {
    const pos = [], idx = [];
    outline.forEach(([x, y]) => pos.push(s * x, y, -L, s * x, y, L));
    for (let i = 0; i < outline.length - 1; i++) { const a = 2 * i; idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2); }
    const geo = new T.BufferGeometry(); geo.setAttribute("position", new T.Float32BufferAttribute(pos, 3)); geo.setIndex(idx); geo.computeVertexNormals();
    g.add(new T.Mesh(geo, new T.MeshLambertMaterial({color: 0x21463a, side: T.DoubleSide})));
    // marks every 5 m on the wall
    for (let y = 500; y < H; y += 500) seg([s * (X - 3), y, -L], [s * (X - 3), y, L]);
    for (let z = -5000; z <= 5000; z += 500) seg([s * (X - 3), R, z], [s * (X - 3), H, z]);
    // goal
    seg([-893, 0, s * L], [-893, 642, s * L]); seg([893, 0, s * L], [893, 642, s * L]); seg([-893, 642, s * L], [893, 642, s * L]);
    const spot = new T.Mesh(new T.PlaneGeometry(1786, 642), new T.MeshBasicMaterial({color: 0xeef4ef, transparent: true, opacity: .16, side: T.DoubleSide}));
    spot.position.set(0, 321, s * L); g.add(spot);
  }
  for (let x = -3500; x <= 3500; x += 500) seg([x, 2, -L], [x, 2, L]);
  for (let z = -5000; z <= 5000; z += 500) seg([-X + R, 2, z], [X - R, 2, z]);
  const lg = new T.BufferGeometry(); lg.setAttribute("position", new T.Float32BufferAttribute(lines, 3));
  g.add(new T.LineSegments(lg, new T.LineBasicMaterial({color: C.line, transparent: true, opacity: .55})));
  return g;
}
function car() {
  const g = new T.Group(), m = c => new T.MeshLambertMaterial({color: c}), block = (x, y, z, c, px, py, pz = 0) => { const b = new T.Mesh(new T.BoxGeometry(x, y, z), m(c)); b.position.set(px, py, pz); g.add(b); return b; };
  block(112, 20, 74, C.you, 8, 16); block(48, 18, 58, 0x2a2f33, -4, 34); block(8, 6, 78, 0xffd2a1, -48, 40);
  block(18, 12, 62, 0xffc48a, 62, 13);
  for (const [x, z] of [[42, 40], [42, -40], [-34, 40], [-34, -40]]) { const r = new T.Mesh(new T.CylinderGeometry(17, 17, 14, 18), m(0x14181a)); r.rotation.x = Math.PI / 2; r.position.set(x, 2, z); g.add(r); }
  const f = new T.Mesh(new T.ConeGeometry(17, 90, 14), new T.MeshBasicMaterial({color: 0xffd84d, transparent: true, opacity: .9})); f.rotation.z = Math.PI / 2; f.position.set(-98, 18, 0); g.add(f);
  g.userData.flame = f; return g;
}
function arrow(colour) {
  const g = new T.Group(), mat = new T.MeshBasicMaterial({color: colour, depthTest: false}), t = new T.Mesh(new T.CylinderGeometry(6, 6, 1, 10), mat), c = new T.Mesh(new T.ConeGeometry(18, 46, 14), mat);
  g.add(t, c); g.renderOrder = 5;
  g.set = (o, dir, l) => { g.visible = l > 30; if (!g.visible) return; g.position.copy(o); g.quaternion.setFromUnitVectors(new T.Vector3(0, 1, 0), dir.clone().normalize()); t.scale.y = l; t.position.y = l / 2; c.position.y = l + 18; };
  return g;
}

export class Review {
  constructor(box) {
    this.box = box;
    box.innerHTML = `<div class="screen"><canvas aria-label="3D replay of the attempt"></canvas>
      <span class="tag gapTag"></span><span class="tag youTag"></span><span class="tag ballTag"></span><div class="bubble"></div>
      <div class="cams"><button data-c="side">Side</button><button data-c="you">Behind you</button><button data-c="above">From above</button></div></div>
      <canvas class="curve" height="120" aria-label="Gap to the ball over time"></canvas>
      <div class="controls"><button class="play">Play</button><button class="prev" aria-label="Previous moment">◀</button><button class="next" aria-label="Next moment">▶</button>
      <select aria-label="Playback speed"><option value=".25">25% speed</option><option value=".5" selected>50% speed</option><option value="1">Full speed</option></select><span class="legend"></span></div>`;
    const q = s => box.querySelector(s);
    this.e = {screen: q(".screen"), c: q("canvas"), gapTag: q(".gapTag"), youTag: q(".youTag"), ballTag: q(".ballTag"), bubble: q(".bubble"), curve: q(".curve"), play: q(".play"), legend: q(".legend"), rate: q("select")};
    this.r = new T.WebGLRenderer({canvas: this.e.c, antialias: true, powerPreference: "low-power"});
    this.r.setPixelRatio(Math.min(devicePixelRatio || 1, 1.5));
    this.s = new T.Scene(); this.s.background = new T.Color(C.bg); this.s.fog = new T.Fog(C.bg, 3500, 9000);
    this.s.add(new T.HemisphereLight(0xffffff, 0x4a6a5d, 2.1)); const so = new T.DirectionalLight(0xffffff, 1.6); so.position.set(-1500, 3000, 800); this.s.add(so);
    this.s.add(field());
    this.v = car(); this.s.add(this.v);
    this.b = new T.Mesh(new T.SphereGeometry(91, 28, 18), new T.MeshLambertMaterial({color: 0xcfd8d3})); this.b.add(new T.LineSegments(new T.WireframeGeometry(new T.IcosahedronGeometry(92, 1)), new T.LineBasicMaterial({color: 0x6f857b}))); this.s.add(this.b);
    this.gap = new T.Mesh(new T.CylinderGeometry(5, 5, 1, 8), new T.MeshBasicMaterial({color: C.good, depthTest: false})); this.gap.renderOrder = 4; this.s.add(this.gap);
    this.fv = arrow(C.you); this.fb = arrow(C.ball); this.s.add(this.fv, this.fb);
    // contact point on the ball: red or green = yours, green ring = where to aim
    this.pt = new T.Mesh(new T.SphereGeometry(20, 16, 12), new T.MeshBasicMaterial({color: C.bad, depthTest: false})); this.pt.renderOrder = 6;
    this.target = new T.Mesh(new T.TorusGeometry(30, 7, 10, 28), new T.MeshBasicMaterial({color: C.good, depthTest: false})); this.target.renderOrder = 6; this.s.add(this.pt, this.target);
    // part of the wall a written guide recommends for the first touch: 35 to 45% of its height
    this.zone = new T.Mesh(new T.PlaneGeometry(2600, 204), new T.MeshBasicMaterial({color: C.good, transparent: true, opacity: .2, side: T.DoubleSide, depthWrite: false})); this.zone.rotation.y = Math.PI / 2; this.zone.visible = false; this.s.add(this.zone);
    this.trails = new T.Group(); this.s.add(this.trails);
    this.cam = new T.PerspectiveCamera(42, 2, 10, 14000); this.mode = "side"; this.rot = [0, 0]; this.pos = null;
    this.t = 0; this.playing = false; this.pause = 0; this.f = null; this.raf = 0;
    box.querySelectorAll("[data-c]").forEach(b => b.onclick = () => { this.mode = b.dataset.c; this.rot = [0, 0]; this.pos = null; this.draw(); });
    this.e.play.onclick = () => this.playing ? this.stop() : this.play();
    q(".prev").onclick = () => this.jump(-1); q(".next").onclick = () => this.jump(1);
    let g = null;
    this.e.c.onpointerdown = e => { g = [e.clientX, e.clientY, ...this.rot]; this.e.c.setPointerCapture(e.pointerId); };
    this.e.c.onpointermove = e => { if (!g) return; this.rot = [g[2] - (e.clientX - g[0]) * .008, Math.max(-1, Math.min(1.1, g[3] + (e.clientY - g[1]) * .006))]; this.pos = null; this.draw(); };
    this.e.c.onpointerup = this.e.c.onpointercancel = () => g = null;
    let c = false; const seek = e => { const r = this.e.curve.getBoundingClientRect(); this.stop(); this.t = Math.max(0, Math.min(1, (e.clientX - r.left - 44) / (r.width - 54))) * this.end; this.pos = null; this.draw(); };
    this.e.curve.onpointerdown = e => { c = true; this.e.curve.setPointerCapture(e.pointerId); seek(e); };
    this.e.curve.onpointermove = e => c && seek(e); this.e.curve.onpointerup = this.e.curve.onpointercancel = () => c = false;
    new ResizeObserver(() => { this.pos = null; if (this.f) this.draw(); }).observe(this.e.screen);
  }
  load(film, auto = true) {
    this.stop(); this.f = film; this.end = film.t[film.t.length - 1]; this.t = 0; this.pos = null; this.rot = [0, 0]; this.seen = new Set();
    this.trails.traverse(o => o.geometry && o.geometry.dispose()); this.trails.clear();
    const trail = (pts, colour) => { const p = [], c = []; for (let i = 1; i < pts.length; i++) { p.push(...V(pts[i - 1]), ...V(pts[i])); const q = new T.Color(colour(i)); c.push(q.r, q.g, q.b, q.r, q.g, q.b); }
      const g = new T.BufferGeometry(); g.setAttribute("position", new T.Float32BufferAttribute(p, 3)); g.setAttribute("color", new T.Float32BufferAttribute(c, 3)); this.trails.add(new T.LineSegments(g, new T.LineBasicMaterial({vertexColors: true}))); };
    trail(film.v, i => film.i[i][5] ? 0xffd84d : 0xb56a2a); trail(film.b, () => 0xb9c7c0);
    for (const m of film.moments) { const k = this.index(m.t)[0], s = new T.Mesh(new T.SphereGeometry(16, 12, 8), new T.MeshBasicMaterial({color: C.good})); s.position.copy(V(film.v[k])); this.trails.add(s); }
    const m0 = film.moments.find(m => m.name === "Touch"), k0 = m0 ? this.index(m0.t)[0] : -1;
    this.zone.visible = k0 >= 0;
    if (this.zone.visible) this.zone.position.set(Math.sign(film.b[k0][0]) * 4085, 818, film.b[k0][1]);
    this.draw(); if (auto) this.play();
  }
  index(t) { const L = this.f.t; let a = 0, b = L.length - 1; while (b - a > 1) { const m = (a + b) >> 1; L[m] <= t ? a = m : b = m; } return [a, b, L[b] > L[a] ? Math.max(0, Math.min(1, (t - L[a]) / (L[b] - L[a]))) : 0]; }
  play() { if (!this.f) return; if (this.t >= this.end - 5) { this.t = 0; this.seen = new Set(); this.pos = null; } this.playing = true; this.pause = 0; this.d = 0; this.e.play.textContent = "Pause"; cancelAnimationFrame(this.raf); this.raf = requestAnimationFrame(n => this.loop(n)); }
  stop() { this.playing = false; cancelAnimationFrame(this.raf); this.e.play.textContent = "Play"; }
  jump(s) { const M = this.f.moments, k = s > 0 ? M.findIndex(m => m.t > this.t + 5) : M.findLastIndex(m => m.t < this.t - 5); if (k < 0) return; this.stop(); this.t = M[k].t; M.forEach((m, i) => i <= k ? this.seen.add(i) : this.seen.delete(i)); this.pos = null; this.draw(); }
  loop(n) {
    if (!this.playing || !this.box.isConnected) return;
    const dt = Math.min(60, n - (this.d || n)); this.d = n;
    if (this.pause > 0) this.pause -= dt;
    else {
      const av = this.t; this.t = Math.min(this.end, this.t + dt * +this.e.rate.value);
      const k = this.f.moments.findIndex((m, i) => !this.seen.has(i) && m.t > av - 1 && m.t <= this.t && (this.f.focus == null || m.t === this.f.focus));
      if (k >= 0) { this.seen.add(k); this.t = this.f.moments[k].t; this.pause = 3200; }
    }
    this.draw();
    if (this.t >= this.end && this.pause <= 0) return this.stop();
    this.raf = requestAnimationFrame(x => this.loop(x));
  }
  draw() {
    const f = this.f; if (!f) return;
    const w = this.e.screen.clientWidth, h = this.e.screen.clientHeight; if (!w || !h) return;
    if (this.w !== w || this.hh !== h) { this.w = w; this.hh = h; this.r.setSize(w, h, false); this.cam.aspect = w / h; this.cam.updateProjectionMatrix(); }
    const [a, b, k] = this.index(this.t), mix = (A, n) => V(A[a]).lerp(V(A[b]), n ?? k), P = mix(f.v), B = mix(f.b), I = f.i[a], J = f.i[b], num = q => I[q] + (J[q] - I[q]) * k;
    const av = mix(f.a).normalize(), ha = mix(f.h), dr = new T.Vector3().crossVectors(av, ha).normalize(); ha.crossVectors(dr, av).normalize();
    this.v.position.copy(P); this.v.quaternion.setFromRotationMatrix(new T.Matrix4().makeBasis(av, ha, dr)); this.v.userData.flame.visible = !!I[5];
    this.b.position.copy(B);
    const gapTag = num(0), ra = num(1), rel = B.clone().sub(P), d = rel.length(), u = rel.clone().divideScalar(d || 1), col = gapColour(gapTag);
    this.gap.visible = d > 170; const lg = Math.max(1, d - 145); this.gap.scale.y = lg; this.gap.position.copy(P).addScaledVector(u, 50 + lg / 2); this.gap.quaternion.setFromUnitVectors(new T.Vector3(0, 1, 0), u); this.gap.material.color.set(col);
    const a0 = Math.max(0, a - 1), b0 = Math.min(f.t.length - 1, b + 1), dir = A => V(A[b0]).sub(V(A[a0])), dv = dir(f.v), db = dir(f.b);
    this.fv.set(P, dv, num(2) * 3.2); this.fb.set(B, db, num(3) * 3.2);
    // camera: always frames the car and the ball
    const mid3 = P.clone().add(B).multiplyScalar(.5), near = (f.contacts || []).some(x => Math.abs(x.t - this.t) < 260), size = near ? 560 : Math.max(620, d * 1.25 + 420), dist = size / Math.min(1, this.cam.aspect / 1.7);
    let o;
    if (this.mode === "above") o = new T.Vector3(0, 1, .02);
    else if (this.mode === "you") { o = u.clone().multiplyScalar(-1); o.y = Math.max(o.y, -.1) + .28; }
    else { const s = Math.sign(f.v[Math.floor(f.v.length / 4)][0]) || 1; o = new T.Vector3(-s, .22, -.35 * f.dir); }
    o.normalize(); const sp = new T.Spherical().setFromVector3(o); sp.theta += this.rot[0]; sp.phi = Math.max(.05, Math.min(1.62, sp.phi - this.rot[1])); o.setFromSpherical(sp);
    const spot = mid3.clone().addScaledVector(o, dist); spot.y = Math.max(40, Math.min(spot.y, 3500)); spot.x = Math.max(-4040, Math.min(4040, spot.x));
    if (!this.pos) { this.pos = spot; this.look = mid3; } else { this.pos.lerp(spot, .12); this.look.lerp(mid3, .25); }
    this.cam.position.copy(this.pos); this.cam.lookAt(this.look);
    this.r.render(this.s, this.cam);
    const ct = (f.contacts || []).find(x => Math.abs(x.t - this.t) < 260);
    this.pt.visible = this.target.visible = !!ct;
    if (ct) { this.pt.material.color.set(ct.ok ? C.good : C.bad); this.pt.position.copy(B).addScaledVector(V(ct.you), 91); const n = V(ct.aim).normalize(); this.target.position.copy(B).addScaledVector(n, 91); this.target.quaternion.setFromUnitVectors(new T.Vector3(0, 0, 1), n); this.r.render(this.s, this.cam); }
    // labels
    const put = (e, p, txt, c, dy = 0) => { const q = p.clone().project(this.cam), vis = txt && q.z < 1; e.style.display = vis ? "" : "none"; if (!vis) return; e.textContent = txt; e.style.color = c;
      const lw = e.offsetWidth / 2 + 6; e.style.left = Math.max(lw, Math.min(w - lw, (q.x + 1) / 2 * w)) + "px"; e.style.top = Math.max(18, Math.min(h - 18, (1 - q.y) / 2 * h + dy)) + "px"; };
    const px = 26 * h / 400;
    if (!ct) put(this.e.gapTag, mid3, d > 230 ? num1(gapTag) + " m " + (ra > 2 ? "↘ closing in" : ra < -2 ? "↗ getting away" : "") : "", hex(col), px);
    if (ct) { put(this.e.gapTag, this.pt.position, "Your contact", hex(ct.ok ? C.good : C.bad), -px); put(this.e.ballTag, this.target.position, ct.ok ? "" : "Aim here", hex(C.good), px * 1.3); this.e.youTag.style.display = "none"; }
    else put(this.e.youTag, P, "You " + Math.round(num(2)) + " km/h" + (I[5] ? ", boost" : ""), hex(C.you), px * 2.1);
    if (!ct) put(this.e.ballTag, B, "Ball " + Math.round(num(3)) + " km/h", hex(C.ball), -px * 2.6);
    const m = f.moments.findLast(m => this.t >= m.t - 1 && this.t < m.t + 700) ; this.e.bubble.style.display = m ? "" : "none";
    if (m && this.e.bubble.dataset.k !== m.name + m.t) { this.e.bubble.dataset.k = m.name + m.t; this.e.bubble.replaceChildren(Object.assign(document.createElement("b"), {textContent: (f.moments.indexOf(m) + 1) + ". " + m.name}), document.createTextNode(m.text)); }
    this.box.querySelectorAll("[data-c]").forEach(x => x.setAttribute("aria-pressed", x.dataset.c === this.mode));
    this.graph();
  }
  graph() {
    const c = this.e.curve, f = this.f, D = devicePixelRatio || 1, W = c.clientWidth, H = 120; if (!W) return;
    if (c.width !== Math.round(W * D)) { c.width = Math.round(W * D); c.height = H * D; }
    const g = c.getContext("2d"); g.setTransform(D, 0, 0, D, 0, 0); g.clearRect(0, 0, W, H);
    const x0 = 44, x1 = W - 10, y0 = 10, y1 = 92, X = t => x0 + (x1 - x0) * t / this.end, max = Math.max(5, ...f.i.map(i => i[0])) * 1.08, Y = d => y1 - (y1 - y0) * Math.min(max, d) / max;
    g.font = "13px " + getComputedStyle(document.body).fontFamily; g.textBaseline = "middle"; g.textAlign = "right"; g.fillStyle = "#9db5aa";
    g.fillText("0 m", 38, y1); g.fillText(Math.round(max / 1.08) + " m", 38, Y(max / 1.08)); g.fillText("Boost", 38, 108);
    g.fillStyle = "rgba(123,216,143,.16)"; g.fillRect(x0, Y(3), x1 - x0, y1 - Y(3));
    for (let i = 1; i < f.t.length; i++) {
      g.strokeStyle = hex(gapColour(f.i[i][0])); g.lineWidth = 3; g.beginPath(); g.moveTo(X(f.t[i - 1]), Y(f.i[i - 1][0])); g.lineTo(X(f.t[i]), Y(f.i[i][0])); g.stroke();
      if (f.i[i][5]) { g.fillStyle = "#ffd84d"; g.fillRect(X(f.t[i - 1]), 102, X(f.t[i]) - X(f.t[i - 1]) + .6, 12); }
    }
    this.e.legend.textContent = "Gap to the ball, in metres";
    g.textAlign = "center"; f.moments.forEach((m, i) => { const x = X(m.t); g.fillStyle = "#eef4ef"; g.beginPath(); g.arc(x, 14, 9, 0, 7); g.fill(); g.fillStyle = "#10201b"; g.fillText(i + 1, x, 14.5); g.strokeStyle = "rgba(238,244,239,.25)"; g.lineWidth = 1; g.beginPath(); g.moveTo(x, 24); g.lineTo(x, y1); g.stroke(); });
    g.strokeStyle = "#eef4ef"; g.lineWidth = 2; g.beginPath(); g.moveTo(X(this.t), 2); g.lineTo(X(this.t), 116); g.stroke();
  }
}
