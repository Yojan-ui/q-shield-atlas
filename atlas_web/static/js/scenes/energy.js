// Solar microgrid layer: low-poly panel, battery, light (CRITICAL) and fan (FLEXIBLE) joined by wires.
// Driven only by the live (or replayed, recorded) device readings passed to set(): nothing animates without data.
// Panel glow = solar W relative to the session's peak; wire particles move at a speed that follows mA (none below
// 1 mA); battery fill = estimated %, amber below 3.5 V, red below 3.3 V; light lit only while CRITICAL is on; fan
// spins only while FLEXIBLE is on. flash(part, text) shows a 3 s HTML label over that part.
import { placeLabels } from "./labels.js";

const C = { ok: 0x4ade80, amber: 0xf5b84b, red: 0xff4d5e, wire: 0x3a3a3a, dim: 0x1a1a1a, pqc: 0x5ed3f3, warm: 0xfff1c4 };
const N = 18;  // particles per wire

export function buildEnergy({ THREE, world, group }, { labelsEl, stageEl, thresholds }) {
  const reduced = world.reduced;
  group.add(new THREE.AmbientLight(0xffffff, 0.6));
  const key = new THREE.DirectionalLight(0xffffff, 1.1); key.position.set(5, 10, 7); group.add(key);
  const mat = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.65, flatShading: true, fog: false, ...o });
  const add = (geo, m, x, y, z) => { const o = new THREE.Mesh(geo, m); o.position.set(x, y, z); group.add(o); return o; };

  const post = (r, len, x, z) => add(new THREE.CylinderGeometry(r, r, len, 6), mat(0x555555), x, len / 2, z);

  // panel on a post, tilted to the sky
  post(0.06, 1.6, -4, 0);
  const cellMat = mat(0x0d2230, { emissive: new THREE.Color(C.pqc), emissiveIntensity: 0 });
  const panel = add(new THREE.BoxGeometry(2.4, 0.08, 1.6), cellMat, -4, 1.7, 0);
  panel.rotation.x = -0.55;
  const grid = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(2.4, 0.09, 1.6, 4, 1, 3)), new THREE.LineBasicMaterial({ color: 0x8c8c8c }));
  panel.add(grid);

  // battery: shell (wireframe) + fill box scaled by %
  const BH = 1.6;
  add(new THREE.BoxGeometry(0.9, BH, 0.9), mat(0xffffff, { wireframe: true, transparent: true, opacity: 0.35 }), 0, BH / 2, 0);
  add(new THREE.BoxGeometry(0.34, 0.12, 0.34), mat(0x8c8c8c), 0, BH + 0.06, 0);
  const fillMat = mat(C.ok, { emissive: new THREE.Color(C.ok), emissiveIntensity: 0.25 });
  const fill = add(new THREE.BoxGeometry(0.8, 1, 0.8).translate(0, 0.5, 0), fillMat, 0, 0.02, 0);
  fill.visible = false;  // nothing until a reading arrives

  // light (CRITICAL)
  post(0.05, 1.4, 3.6, -1.3);
  const bulbMat = mat(C.dim, { emissive: new THREE.Color(C.warm), emissiveIntensity: 0 });
  const bulb = add(new THREE.IcosahedronGeometry(0.32, 1), bulbMat, 3.6, 1.6, -1.3);

  // fan (FLEXIBLE)
  post(0.05, 1.4, 3.6, 1.4);
  const fan = new THREE.Group(); fan.position.set(3.6, 1.6, 1.4); fan.rotation.y = -0.9; group.add(fan);
  const bladeMat = mat(0x6a6a6a);
  fan.add(new THREE.Mesh(new THREE.CylinderGeometry(0.1, 0.1, 0.12, 8).rotateX(Math.PI / 2), mat(0x8c8c8c)));
  for (let i = 0; i < 3; i++) {
    const b = new THREE.Mesh(new THREE.BoxGeometry(0.16, 0.6, 0.03).translate(0, 0.36, 0), bladeMat);
    b.rotation.z = (i * Math.PI * 2) / 3; fan.add(b);
  }
  const ring = new THREE.Mesh(new THREE.TorusGeometry(0.75, 0.025, 4, 18), mat(0x555555)); fan.add(ring);

  // wires (curves) + particles
  const wire = (pts) => {
    const curve = new THREE.CatmullRomCurve3(pts.map((p) => new THREE.Vector3(...p)));
    group.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 40, 0.03, 4), mat(C.wire)));
    const pos = new Float32Array(N * 3), g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    const pm = new THREE.PointsMaterial({ color: C.pqc, size: 0.14, transparent: true, opacity: 0.95, depthWrite: false, fog: false });
    const pts3 = new THREE.Points(g, pm); pts3.frustumCulled = false; pts3.visible = false; group.add(pts3);
    return { curve, pos, g, pts: pts3, phase: 0, speed: 0 };
  };
  const wires = {
    solar: wire([[-4, 1.2, 0], [-3, 0.1, 0.2], [-1, 0.05, 0.2], [-0.45, 0.4, 0]]),
    critical: wire([[0.45, 0.4, 0], [1.6, 0.05, -0.6], [3.2, 0.05, -1.3], [3.6, 0.1, -1.3]]),
    flexible: wire([[0.45, 0.6, 0.2], [1.6, 0.05, 0.8], [3.2, 0.05, 1.4], [3.6, 0.1, 1.4]]),
  };
  const v3 = new THREE.Vector3();
  const place = (w) => {
    for (let i = 0; i < N; i++) { w.curve.getPointAt((w.phase + i / N) % 1, v3); w.pos.set([v3.x, v3.y + 0.04, v3.z], i * 3); }
    w.g.attributes.position.needsUpdate = true;
  };
  Object.values(wires).forEach(place);

  // HTML labels over parts
  const anchors = { panel: [-4, 2.6, 0], battery: [0, BH + 0.5, 0], critical: [3.6, 2.2, -1.3], flexible: [3.6, 2.6, 1.4] };
  const L = Object.keys(anchors).map((part) => {
    const e = document.createElement("span"); e.className = "en3-label"; e.hidden = true; labelsEl.append(e);
    return { part, e, x: 0, y: 0, off: true, until: 0, pin: true };
  });
  const placed = [], pv = new THREE.Vector3();
  world.fit(group, [[-5.4, -0.2, -2], [4.6, 3, 2.2]], 1.15);

  let state = null, peakW = 0.1, clock = 0, fanAngle = 0;
  const speedOf = (mA) => ((mA ?? null) === null || Math.abs(mA) < 1 ? 0 : Math.min(1.2, 0.08 + Math.abs(mA) / 400));  // loops / s

  return {
    // r: device reading; pct: estimated battery % (or null)
    set(r, pct) {
      state = r;
      const sW = r.solarmW === null ? null : r.solarmW / 1000;
      if (sW !== null) peakW = Math.max(peakW, sW);
      cellMat.emissiveIntensity = sW === null ? 0 : 1.6 * Math.max(0, sW) / peakW;
      fill.visible = pct !== null; if (pct !== null) fill.scale.y = Math.max(0.001, (pct / 100) * (BH - 0.06));
      const col = r.battV === null ? 0x555555 : !thresholds ? 0xffffff : r.battV < thresholds.critical_off ? C.red : r.battV < thresholds.flexible_off ? C.amber : C.ok;
      fillMat.color.setHex(col); fillMat.emissive.setHex(col);
      bulbMat.emissiveIntensity = r.critical ? 2.2 : 0; bulbMat.color.setHex(r.critical ? C.warm : C.dim);
      bladeMat.color.setHex(r.flexible ? 0xe6e6e6 : 0x4a4a4a);
      wires.solar.speed = speedOf(r.solarmA);
      wires.critical.speed = r.critical ? speedOf(r.loadmA) : 0;
      wires.flexible.speed = r.flexible ? speedOf(r.loadmA) : 0;
      for (const w of Object.values(wires)) w.pts.visible = w.speed > 0;
    },
    flash(part, text) {
      const l = L.find((x) => x.part === part); if (!l) return;
      l.e.textContent = text; l.until = clock + 3;
    },
    update(dt) {
      clock += dt;
      if (state && state.flexible && !reduced) { fanAngle += dt * 9; fan.children.forEach((c, i) => { if (i > 0 && c !== ring) c.rotation.z = fanAngle + ((i - 1) * Math.PI * 2) / 3; }); }
      for (const w of Object.values(wires)) if (w.speed > 0 && !reduced) { w.phase = (w.phase + dt * w.speed) % 1; place(w); }
      const b = stageEl.getBoundingClientRect();
      group.updateMatrixWorld();
      for (const l of L) {
        l.off = clock > l.until;
        if (l.off) continue;
        pv.set(...anchors[l.part]).applyMatrix4(group.matrixWorld).project(world.camera);
        l.off = pv.z > 1; l.x = ((pv.x + 1) / 2) * b.width; l.y = ((1 - pv.y) / 2) * b.height;
      }
      placeLabels(L, b.width, b.height, placed);
    },
    dispose() { labelsEl.replaceChildren(); },
  };
}
