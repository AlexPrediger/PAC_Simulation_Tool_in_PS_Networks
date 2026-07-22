// Protocol sequence diagrams: two devices, steps top-to-bottom, arrows showing
// who requests and who answers, with real on-the-wire timing derived from the
// selected bus speed.
//
// Timing model
//   Modbus RTU  : 11 bits per character (1 start + 8 data + parity/stop), so
//                 frame time = bytes * 11 / baud. Frames are separated by the
//                 t3.5 silent interval (3.5 characters, or a fixed 1.75 ms
//                 above 19200 baud, per the Modbus serial spec).
//   Modbus TCP  : 8 bits per byte on Ethernet, MBAP header instead of CRC and
//                 no silent interval.
//   GOOSE       : 8 bits per byte on Ethernet; the meaningful timing is the
//                 retransmission profile (T1 -> T2 -> T3 -> T0), not the wire time.
(function () {
  "use strict";

  const fmt = (ms) => {
    if (!ms) return "0 ms";
    if (ms < 0.001) return (ms * 1e6).toFixed(0) + " ns";
    if (ms < 1) return (ms * 1000).toFixed(1) + " µs";
    if (ms < 1000) return ms.toFixed(ms < 10 ? 2 : 1) + " ms";
    return (ms / 1000).toFixed(2) + " s";
  };

  function frameBytes(step, speed) {
    return speed.mode === "rtu" ? step.rtu : speed.mode === "tcp" ? step.tcp : step.eth;
  }

  function frameMs(step, speed) {
    const bits = speed.mode === "rtu" ? 11 : 8;
    return (frameBytes(step, speed) * bits * 1000) / speed.bps;
  }

  function gapMs(step, speed) {
    if (step.ms != null) return step.ms; // protocol interval (GOOSE T1/T2/T3/T0)
    if (speed.mode !== "rtu") return null; // no silent interval off the serial bus
    // t3.5: 3.5 character times, but fixed at 1.75 ms above 19200 baud.
    return speed.bps > 19200 ? 1.75 : (step.chars * 11 * 1000) / speed.bps;
  }

  // Steps that actually apply at this speed (silent intervals are serial-only).
  function activeSteps(m, speed) {
    return m.steps.filter((s) => s.t !== "g" || gapMs(s, speed) != null);
  }

  function arrowHead(tip, fx, fy, len, w) {
    let dx = tip.x - fx, dy = tip.y - fy;
    const L = Math.hypot(dx, dy) || 1;
    dx /= L; dy /= L;
    const bx = tip.x - dx * len, by = tip.y - dy * len;
    const px = -dy, py = dx;
    const f = (v) => v.toFixed(1);
    return `${f(tip.x)},${f(tip.y)} ${f(bx + px * w)},${f(by + py * w)} ${f(bx - px * w)},${f(by - py * w)}`;
  }

  const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c]);

  const W = 560, GUT = 78, XA = 196, XB = 494;
  const HEAD = 40, ROW_F = 44, ROW_G = 26;

  // Playback: each step is held for its real duration x a slow-motion factor, so
  // the animation keeps the protocol's proportions (a 10 ms response really does
  // linger ~2.5x longer than a 4 ms silence) instead of a flat tick.
  //
  // The factor is derived per diagram from the shortest *meaningful* step, so
  // everything clears MIN_DWELL. Steps far below that (a 10 us GOOSE frame next
  // to a 1 s heartbeat spans ~100000:1) are ignored when picking the factor, and
  // anything that would run past MAX_DWELL is capped and flagged "compressed".
  const MIN_DWELL = 350, MAX_DWELL = 2600;
  const REDUCE = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const fmtFactor = (f) =>
    f >= 1e6 ? (f / 1e6).toFixed(1).replace(/\.0$/, "") + "M" : f >= 1e3 ? Math.round(f / 1e3) + "k" : Math.round(f);

  function pace(rows) {
    const durs = rows.map((r) => r.dur).filter((d) => d > 0);
    if (!durs.length) {
      rows.forEach((r) => (r.dwell = MIN_DWELL));
      return 1;
    }
    const maxD = Math.max(...durs);
    // ignore negligible steps (<1/1000 of the longest) when choosing the factor
    const meaningful = durs.filter((d) => d >= maxD / 1000);
    const factor = MIN_DWELL / Math.min(...meaningful);
    rows.forEach((r) => {
      const want = r.dur > 0 ? r.dur * factor : MIN_DWELL;
      r.dwell = Math.min(MAX_DWELL, Math.max(MIN_DWELL, want));
      r.compressed = want > MAX_DWELL;
    });
    return factor;
  }

  function render(m) {
    const host = document.getElementById(m.el);
    if (!host) return;
    const speed = m.speeds[m.speedIdx];
    const steps = activeSteps(m, speed);

    // lay out rows + accumulate time
    let y = HEAD + 18, t = 0;
    const rows = [];
    for (const s of steps) {
      const h = s.t === "f" ? ROW_F : ROW_G;
      const dur = s.t === "f" ? frameMs(s, speed) : s.t === "g" ? gapMs(s, speed) : 0;
      rows.push({ s, y, h, t0: t, dur });
      t += dur;
      y += h;
    }
    const H = y + 20;
    m.rows = rows;
    m.total = t;
    m.factor = pace(rows);

    let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(m.aria)}">`;
    // lifelines
    for (const x of [XA, XB]) svg += `<line class="life" x1="${x}" y1="${HEAD}" x2="${x}" y2="${H - 6}"/>`;
    // actor headers
    m.actors.forEach((a, i) => {
      const x = i === 0 ? XA : XB;
      svg += `<g class="actor"><rect x="${x - 86}" y="2" width="172" height="${HEAD - 8}" rx="7"/>` +
        `<text class="an" x="${x}" y="17" text-anchor="middle">${esc(a.label)}</text>` +
        `<text class="as" x="${x}" y="28" text-anchor="middle">${esc(a.sub)}</text></g>`;
    });

    rows.forEach((r, i) => {
      const s = r.s;
      if (s.t === "f") {
        const yy = r.y + 22;
        const from = s.dir > 0 ? XA : XB, to = s.dir > 0 ? XB : XA;
        const tip = { x: to + (s.dir > 0 ? -1 : 1) * 2, y: yy };
        const cls = "k-" + (s.kind || (s.dir > 0 ? "req" : "res"));
        svg += `<g class="step ${cls}" data-step="${i}">` +
          `<line class="arw" x1="${from}" y1="${yy}" x2="${tip.x}" y2="${yy}"/>` +
          `<polygon class="head" points="${arrowHead(tip, from, yy, 8, 4)}"/>` +
          `<text class="lbl" x="${(XA + XB) / 2}" y="${yy - 7}" text-anchor="middle">${esc(s.label)}</text>` +
          `<text class="meta" x="${(XA + XB) / 2}" y="${yy + 14}" text-anchor="middle">` +
          `${frameBytes(s, speed)} B · ${fmt(r.dur)}</text>` +
          `<text class="tick" x="${GUT - 12}" y="${yy + 3}" text-anchor="end">${fmt(r.t0)}</text></g>`;
      } else if (s.t === "g") {
        const yy = r.y + 16;
        svg += `<g class="step k-gap" data-step="${i}">` +
          `<text class="gap" x="${(XA + XB) / 2}" y="${yy}" text-anchor="middle">` +
          `⋯ ${esc(s.label)} · ${fmt(r.dur)}</text>` +
          `<text class="tick" x="${GUT - 12}" y="${yy}" text-anchor="end">${fmt(r.t0)}</text></g>`;
      } else {
        const yy = r.y + 16;
        svg += `<g class="step k-event" data-step="${i}">` +
          `<text class="evt" x="${(XA + XB) / 2}" y="${yy}" text-anchor="middle">${esc(s.label)}</text>` +
          `<text class="tick" x="${GUT - 12}" y="${yy}" text-anchor="end">${fmt(r.t0)}</text></g>`;
      }
    });
    svg += "</svg>";
    host.innerHTML = svg;

    const tot = document.getElementById(m.totalEl);
    if (tot) {
      tot.textContent =
        `${steps.filter((s) => s.t === "f").length} frames · total ${fmt(t)} · slow-mo ×${fmtFactor(m.factor)}`;
    }
    m.i = Math.min(m.i || 0, rows.length - 1);
    highlight(m);
    schedule(m);
  }

  function highlight(m) {
    const host = document.getElementById(m.el);
    if (!host || !m.rows) return;
    host.querySelectorAll(".step").forEach((el) => el.classList.remove("on"));
    const r = m.rows[m.i];
    if (!r) return;
    const el = host.querySelector(`[data-step="${m.i}"]`);
    if (el) el.classList.add("on");
    const cap = document.getElementById(m.cap);
    if (!cap) return;
    const s = r.s;
    const who = s.t === "f" ? (s.dir > 0 ? `${m.actors[0].label} → ${m.actors[1].label}` : `${m.actors[1].label} → ${m.actors[0].label}`) : "";
    cap.textContent = `t = ${fmt(r.t0)}   ${who ? who + "   " : ""}${s.label}` +
      (r.dur ? `   (${fmt(r.dur)})` : "") + (r.compressed ? "   · compressed" : "");
    cap.className = "sm-cap" + (s.kind ? " k-" + s.kind : "");
  }

  // Hold each step for its own scaled duration, then advance.
  function schedule(m) {
    clearTimeout(m.timer);
    if (REDUCE || !m.rows || !m.rows.length) return;
    const dwell = (m.rows[m.i] && m.rows[m.i].dwell) || MIN_DWELL;
    m.timer = setTimeout(() => {
      m.i = (m.i + 1) % m.rows.length;
      highlight(m);
      schedule(m);
    }, dwell);
  }

  const MACHINES = [
    {
      el: "sm-modbus", cap: "cap-modbus", sel: "spd-modbus", totalEl: "tot-modbus",
      aria: "Modbus master/slave message sequence with timing",
      actors: [{ label: "MASTER", sub: "client · poller" }, { label: "SLAVE", sub: "server · unit 1" }],
      speeds: [
        { label: "1200 baud · RTU", bps: 1200, mode: "rtu" },
        { label: "9600 baud · RTU", bps: 9600, mode: "rtu", def: true },
        { label: "19200 baud · RTU", bps: 19200, mode: "rtu" },
        { label: "115200 baud · RTU", bps: 115200, mode: "rtu" },
        { label: "100 Mbit/s · TCP", bps: 100e6, mode: "tcp" },
      ],
      steps: [
        { t: "f", dir: 1, label: "FC03 read holding[0..1]", rtu: 8, tcp: 12 },
        { t: "g", label: "t3.5 silent interval", chars: 3.5 },
        { t: "f", dir: -1, label: "response · [230, 231]", rtu: 9, tcp: 13, kind: "res" },
        { t: "g", label: "t3.5 silent interval", chars: 3.5 },
        { t: "f", dir: 1, label: "FC06 write holding[2] = 42", rtu: 8, tcp: 12 },
        { t: "g", label: "t3.5 silent interval", chars: 3.5 },
        { t: "f", dir: -1, label: "echo · write confirmed", rtu: 8, tcp: 12, kind: "res" },
        { t: "g", label: "t3.5 silent interval", chars: 3.5 },
        { t: "f", dir: 1, label: "FC03 read register 65535", rtu: 8, tcp: 12 },
        { t: "g", label: "t3.5 silent interval", chars: 3.5 },
        { t: "f", dir: -1, label: "exception 0x83 · illegal address", rtu: 5, tcp: 9, kind: "err" },
      ],
    },
    {
      el: "sm-goose", cap: "cap-goose", sel: "spd-goose", totalEl: "tot-goose",
      aria: "GOOSE publisher to subscriber message sequence with timing",
      actors: [{ label: "PUBLISHER", sub: "relay IED" }, { label: "SUBSCRIBER", sub: "breaker IED" }],
      speeds: [
        { label: "10 Mbit/s", bps: 10e6, mode: "eth" },
        { label: "100 Mbit/s", bps: 100e6, mode: "eth", def: true },
        { label: "1 Gbit/s", bps: 1000e6, mode: "eth" },
      ],
      steps: [
        { t: "f", dir: 1, label: "heartbeat · stNum 1 · sqNum 8", eth: 133, kind: "pub" },
        { t: "g", label: "T0 heartbeat interval", ms: 1000 },
        { t: "f", dir: 1, label: "heartbeat · stNum 1 · sqNum 9", eth: 133, kind: "pub" },
        { t: "e", label: "⚡ trip — the value changes" },
        { t: "f", dir: 1, label: "stNum 2 · sqNum 0 · [true]", eth: 133, kind: "event" },
        { t: "g", label: "T1 fast retransmit", ms: 4 },
        { t: "f", dir: 1, label: "stNum 2 · sqNum 1", eth: 133, kind: "pub" },
        { t: "g", label: "T2", ms: 8 },
        { t: "f", dir: 1, label: "stNum 2 · sqNum 2", eth: 133, kind: "pub" },
        { t: "g", label: "T3", ms: 16 },
        { t: "f", dir: 1, label: "stNum 2 · sqNum 3", eth: 133, kind: "pub" },
        { t: "g", label: "back to T0", ms: 1000 },
      ],
    },
  ];

  MACHINES.forEach((m) => {
    m.i = 0;
    m.speedIdx = Math.max(0, m.speeds.findIndex((s) => s.def));
    const sel = document.getElementById(m.sel);
    if (sel) {
      sel.innerHTML = m.speeds.map((s, i) => `<option value="${i}"${i === m.speedIdx ? " selected" : ""}>${esc(s.label)}</option>`).join("");
      sel.addEventListener("change", () => { m.speedIdx = Number(sel.value); m.i = 0; render(m); });
    }
    render(m);
  });

})();
