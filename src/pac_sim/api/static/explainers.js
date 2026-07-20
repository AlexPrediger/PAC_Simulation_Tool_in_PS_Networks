// Animated protocol state-machine diagrams (Modbus + IEC 61850 GOOSE).
// Each machine is pure data (nodes, edges, an animation sequence); the renderer
// draws an SVG and a small timer walks the sequence, highlighting the current
// state + transition and updating a caption. Self-contained; touches only its
// own DOM ids.
(function () {
  "use strict";

  // -- geometry helpers -----------------------------------------------------
  // Point on a node's rectangle border in the direction of (tx, ty).
  function border(n, tx, ty) {
    const dx = tx - n.cx, dy = ty - n.cy;
    if (!dx && !dy) return { x: n.cx, y: n.cy };
    const sx = dx ? n.w / 2 / Math.abs(dx) : Infinity;
    const sy = dy ? n.h / 2 / Math.abs(dy) : Infinity;
    const s = Math.min(sx, sy);
    return { x: n.cx + dx * s, y: n.cy + dy * s };
  }

  // Arrowhead polygon with its tip at `tip`, pointing away from (fx, fy).
  function arrowHead(tip, fx, fy, len, w) {
    let dx = tip.x - fx, dy = tip.y - fy;
    const L = Math.hypot(dx, dy) || 1;
    dx /= L;
    dy /= L;
    const bx = tip.x - dx * len, by = tip.y - dy * len;
    const px = -dy, py = dx;
    const f = (v) => v.toFixed(1);
    return `${f(tip.x)},${f(tip.y)} ${f(bx + px * w)},${f(by + py * w)} ${f(bx - px * w)},${f(by - py * w)}`;
  }

  function edgeSvg(e, byId) {
    const a = byId[e.from], b = byId[e.to];
    const midx = (a.cx + b.cx) / 2, midy = (a.cy + b.cy) / 2;
    let d, tip, fromPt, lx, ly;
    if (e.curve) {
      let dx = b.cx - a.cx, dy = b.cy - a.cy;
      const L = Math.hypot(dx, dy) || 1;
      const ctrl = { x: midx + (-dy / L) * e.curve, y: midy + (dx / L) * e.curve };
      const s = border(a, ctrl.x, ctrl.y), t = border(b, ctrl.x, ctrl.y);
      d = `M ${s.x.toFixed(1)} ${s.y.toFixed(1)} Q ${ctrl.x.toFixed(1)} ${ctrl.y.toFixed(1)} ${t.x.toFixed(1)} ${t.y.toFixed(1)}`;
      tip = t;
      fromPt = ctrl;
      lx = ctrl.x;
      ly = ctrl.y;
    } else {
      const s = border(a, b.cx, b.cy), t = border(b, a.cx, a.cy);
      d = `M ${s.x.toFixed(1)} ${s.y.toFixed(1)} L ${t.x.toFixed(1)} ${t.y.toFixed(1)}`;
      tip = t;
      fromPt = s;
      lx = midx;
      ly = midy;
    }
    const head = arrowHead(tip, fromPt.x, fromPt.y, 9, 4.5);
    const kind = e.kind ? " k-" + e.kind : "";
    return (
      `<g class="edge${kind}" data-edge="${e.from}>${e.to}">` +
      `<path d="${d}"/><polygon class="head" points="${head}"/>` +
      `<text class="elbl" x="${(lx + (e.ldx || 0)).toFixed(1)}" y="${(ly + (e.ldy || -4)).toFixed(1)}" text-anchor="middle">${e.label}</text></g>`
    );
  }

  function selfLoopSvg(e, byId) {
    const n = byId[e.node];
    const top = n.cy - n.h / 2, up = 20;
    const x1 = n.cx - n.w * 0.22, x2 = n.cx + n.w * 0.22;
    const d = `M ${x1} ${top} C ${x1} ${top - up} ${x2} ${top - up} ${x2} ${top}`;
    const head = arrowHead({ x: x2, y: top }, x2, top - up, 7, 3.5);
    const kind = e.kind ? " k-" + e.kind : "";
    // Label beside the loop so it never clips above the diagram.
    return (
      `<g class="edge${kind}" data-edge="self:${e.node}">` +
      `<path d="${d}"/><polygon class="head" points="${head}"/>` +
      `<text class="elbl" x="${(x2 + 6).toFixed(1)}" y="${(top - up + 5).toFixed(1)}" text-anchor="start">${e.label}</text></g>`
    );
  }

  function nodeSvg(n) {
    const x = n.cx - n.w / 2, y = n.cy - n.h / 2;
    const sub = n.sub
      ? `<text class="sub" x="${n.cx}" y="${n.cy + 12}" text-anchor="middle">${n.sub}</text>`
      : "";
    const ly = n.sub ? n.cy - 2 : n.cy + 4;
    return (
      `<g class="node" data-node="${n.id}">` +
      `<rect x="${x}" y="${y}" width="${n.w}" height="${n.h}" rx="9"/>` +
      `<text class="lbl" x="${n.cx}" y="${ly}" text-anchor="middle">${n.label}</text>${sub}</g>`
    );
  }

  function render(m) {
    const el = document.getElementById(m.el);
    if (!el) return;
    const byId = {};
    m.nodes.forEach((n) => (byId[n.id] = n));
    let s = `<svg viewBox="${m.viewBox}" role="img" aria-label="${m.aria}">`;
    (m.edges || []).forEach((e) => (s += e.node ? selfLoopSvg(e, byId) : edgeSvg(e, byId)));
    m.nodes.forEach((n) => (s += nodeSvg(n)));
    el.innerHTML = s + "</svg>";
  }

  function applyStep(m) {
    const el = document.getElementById(m.el);
    if (!el) return;
    el.querySelectorAll(".active,.k-error,.k-event,.k-warn").forEach((n) =>
      n.classList.remove("active", "k-error", "k-event", "k-warn"),
    );
    const step = m.seq[m.i];
    const node = el.querySelector(`[data-node="${step.node}"]`);
    if (node) node.classList.add("active");
    if (step.edge) {
      const edge = el.querySelector(`[data-edge="${step.edge}"]`);
      if (edge) {
        edge.classList.add("active");
        if (step.kind) edge.classList.add("k-" + step.kind);
      }
    }
    const cap = document.getElementById(m.cap);
    if (cap) {
      cap.textContent = step.cap;
      cap.className = "sm-cap" + (step.kind ? " k-" + step.kind : "");
    }
  }

  // -- machines -------------------------------------------------------------
  const MACHINES = [
    {
      el: "sm-modbus",
      cap: "cap-modbus",
      viewBox: "0 0 360 210",
      aria: "Modbus client transaction state machine",
      nodes: [
        { id: "disc", cx: 180, cy: 42, w: 130, h: 40, label: "Disconnected" },
        { id: "idle", cx: 86, cy: 160, w: 122, h: 48, label: "Idle", sub: "connected" },
        { id: "wait", cx: 292, cy: 160, w: 134, h: 48, label: "Awaiting reply" },
      ],
      edges: [
        { from: "disc", to: "idle", label: "connect :502", ldx: -34, ldy: -2 },
        { from: "idle", to: "wait", label: "request ▶", curve: -30, ldy: -6 },
        { from: "wait", to: "idle", label: "◀ reply", curve: 30, ldy: 15 },
        { from: "wait", to: "disc", label: "timeout ✕", kind: "error", ldx: 40, ldy: -2 },
      ],
      seq: [
        { node: "idle", edge: "disc>idle", cap: "TCP connect to :502 — ready to poll" },
        { node: "wait", edge: "idle>wait", cap: "▶ read holding[0..1]  (FC03)" },
        { node: "idle", edge: "wait>idle", cap: "◀ response: [230, 231]" },
        { node: "wait", edge: "idle>wait", cap: "▶ write holding[2] = 42  (FC06)" },
        { node: "idle", edge: "wait>idle", cap: "◀ echo — write confirmed" },
        { node: "wait", edge: "idle>wait", cap: "▶ read register 65535" },
        { node: "idle", edge: "wait>idle", cap: "◀ exception 0x83 — illegal data address", kind: "error" },
        { node: "wait", edge: "idle>wait", cap: "▶ request… device stops responding" },
        { node: "disc", edge: "wait>disc", cap: "✕ timeout — no reply → disconnected", kind: "error" },
      ],
    },
    {
      el: "sm-goose-pub",
      cap: "cap-goose-pub",
      viewBox: "0 0 360 224",
      aria: "GOOSE publisher retransmission state machine",
      nodes: [
        { id: "stable", cx: 180, cy: 46, w: 154, h: 46, label: "Stable", sub: "T0 · slow resend" },
        { id: "t1", cx: 300, cy: 120, w: 96, h: 44, label: "Burst", sub: "T1 · fast" },
        { id: "t2", cx: 180, cy: 192, w: 92, h: 40, label: "T2 resend" },
        { id: "t3", cx: 60, cy: 120, w: 92, h: 40, label: "T3 resend" },
      ],
      edges: [
        { node: "stable", label: "heartbeat · sqNum++" },
        { from: "stable", to: "t1", label: "⚡ event", kind: "event", ldx: 26, ldy: -4 },
        { from: "t1", to: "t2", label: "resend", ldx: 24, ldy: 10 },
        { from: "t2", to: "t3", label: "resend", ldx: -24, ldy: 10 },
        { from: "t3", to: "stable", label: "settle", ldx: -24, ldy: -4 },
      ],
      seq: [
        { node: "stable", edge: "self:stable", cap: "heartbeat — stNum 1, sqNum 8, [false]" },
        { node: "stable", edge: "self:stable", cap: "heartbeat — stNum 1, sqNum 9, [false]" },
        { node: "t1", edge: "stable>t1", cap: "⚡ trip! stNum 2, sqNum 0, [true] — sent immediately", kind: "event" },
        { node: "t2", edge: "t1>t2", cap: "resend fast — sqNum 1 (interval doubling)" },
        { node: "t3", edge: "t2>t3", cap: "resend — sqNum 2" },
        { node: "stable", edge: "t3>stable", cap: "settled — back to slow heartbeat (stNum 2)" },
      ],
    },
    {
      el: "sm-goose-sub",
      cap: "cap-goose-sub",
      viewBox: "0 0 380 150",
      aria: "GOOSE subscriber liveness state machine",
      nodes: [
        { id: "waiting", cx: 58, cy: 70, w: 92, h: 44, label: "Waiting" },
        { id: "live", cx: 190, cy: 70, w: 88, h: 46, label: "Live", sub: "fresh" },
        { id: "stale", cx: 322, cy: 70, w: 84, h: 44, label: "Stale" },
      ],
      edges: [
        { node: "live", label: "within TAL" },
        { from: "waiting", to: "live", label: "first frame", ldy: -30 },
        { from: "live", to: "stale", label: "TAL expired", kind: "warn", ldy: -30 },
        { from: "stale", to: "live", label: "frame arrives", curve: -44, ldy: 16 },
      ],
      seq: [
        { node: "waiting", cap: "no frame yet — waiting for the publisher" },
        { node: "live", edge: "waiting>live", cap: "first frame received → Live" },
        { node: "live", edge: "self:live", cap: "frame within timeAllowedToLive → still Live" },
        { node: "live", edge: "self:live", cap: "…and again — publisher healthy" },
        { node: "stale", edge: "live>stale", cap: "no frame within timeAllowedToLive → Stale", kind: "warn" },
        { node: "live", edge: "stale>live", cap: "a frame arrives → back to Live" },
      ],
    },
  ];

  MACHINES.forEach((m) => {
    m.i = 0;
    render(m);
    applyStep(m);
  });

  const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reduce) {
    setInterval(() => {
      MACHINES.forEach((m) => {
        m.i = (m.i + 1) % m.seq.length;
        applyStep(m);
      });
    }, 1800);
  }
})();
