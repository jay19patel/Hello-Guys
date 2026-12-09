/* Creative Studio pack runtime: builds every scene of window.PACK and one paused GSAP timeline for HyperFrames.
   Deterministic: no Math.random, no wall clock; every motion is placed on the timeline at an absolute time. */
(function () {
  const P = window.PACK;
  const POST = P.format === 'post';
  const tl = gsap.timeline({ paused: true });
  const root = document.getElementById('root');
  const D = (s) => (POST ? Math.min(s, 0.25) : s);  // carousel slides: everything lands fast before the still

  const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const rich = (s) => esc(s).replace(/\*([^*]+)\*/g, '<em>$1</em>');
  const plain = (s) => String(s || '').replace(/\*/g, '');
  function rng(seed) { return () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
  const IN = { autoAlpha: 1, y: 0, x: 0, scale: 1, filter: 'blur(0px)', duration: D(0.55), ease: 'power3.out' };
  function pop(t, at, from) { tl.fromTo(t, Object.assign({ autoAlpha: 0, y: 34, filter: 'blur(10px)' }, from || {}), Object.assign({}, IN), at); }
  function words(s) {  // "Make it *safe*" -> word spans, starred words in <em>
    const src = String(s || ''); const re = /\*([^*]+)\*|([^\s*]+)/g; let m, html = '', end = 0;
    while ((m = re.exec(src))) {
      const gap = m.index > end && /\s/.test(src.slice(end, m.index)) ? ' ' : '';  // "*code*?" keeps the ? attached
      const parts = m[1] ? m[1].split(/\s+/).map((w) => `<span class="w"><em>${esc(w)}</em></span>`) : [`<span class="w">${esc(m[2])}</span>`];
      html += (html ? gap : '') + parts.join(' '); end = m.index + m[0].length;
    }
    return html;
  }
  function typeW(node, n, at, cps) { tl.to(node, { width: n + 'ch', duration: D(Math.min(n / (cps || 18), 1.6)), ease: `steps(${Math.max(1, n)})` }, at); }
  function typeChars(node, text, at, cps) {  // any font: reveal characters one by one
    const spans = [...String(text)].map((ch) => { const s = el('span', null); s.textContent = ch; s.style.display = 'none'; node.appendChild(s); return s; });
    spans.forEach((s, k) => tl.set(s, { display: 'inline' }, at + (POST ? 0 : k / (cps || 14))));
  }
  function blink(node, a, b) { if (POST) return; for (let t = a; t < b - 0.5; t += 1) tl.set(node, { opacity: 0 }, t + 0.5).set(node, { opacity: 1 }, t + 1); }
  function countUp(node, value, at, dur, from) {
    const m = String(value).match(/^([^\d-]*)(-?[\d.,]+)(.*)$/);
    if (!m) { node.textContent = value; return; }
    const num = parseFloat(m[2].replace(/,/g, '')); const dec = (m[2].split('.')[1] || '').length;
    const pre = el('span', null, esc(m[1])); const mid = el('span'); const post = el('span', null, esc(m[3]));
    node.textContent = ''; node.append(pre, mid, post);
    const obj = { v: from || 0 };
    mid.textContent = fmt(obj.v);
    function fmt(v) { const s = v.toFixed(dec); return m[2].includes(',') ? Number(s).toLocaleString('en-IN', { minimumFractionDigits: dec }) : s; }
    // textContent tween with snap is seek-safe (no callbacks needed)
    tl.fromTo(mid, { textContent: from || 0 }, { textContent: num, duration: D(dur), ease: 'power2.out', snap: { textContent: dec ? 0.1 : 1 } }, at);
  }

  // ---------- background ----------
  const bg = el('div', 'bg'); root.appendChild(bg);
  const blobs = [['#c9d8ff', 0.1, 0.15, 0.55], ['#e3d4ff', 0.75, 0.1, 0.5], ['#cfe9ff', 0.6, 0.75, 0.6], ['#ffe1d6', 0.05, 0.8, 0.35]];
  blobs.forEach(([c, x, y, s], k) => {
    const b = el('div', 'blob'); const size = Math.max(P.w, P.h) * s;
    Object.assign(b.style, { background: c, width: size + 'px', height: size + 'px', left: (x * P.w - size / 2) + 'px', top: (y * P.h - size / 2) + 'px' });
    bg.appendChild(b);
    if (!POST) tl.to(b, { x: (k % 2 ? -1 : 1) * P.w * 0.08, y: (k < 2 ? 1 : -1) * P.h * 0.06, duration: 9 + k * 2, ease: 'sine.inOut', repeat: Math.ceil(P.end / (9 + k * 2)), yoyo: true }, 0);
  });

  function moodLayer(mood, seed) {
    const m = el('div', 'moodbg');
    if (mood === 'dark') m.appendChild(el('div', 'arc'));
    if (mood === 'sky') {
      const r = rng(seed + 7);
      for (let k = 0; k < 9; k++) {
        const c = el('div', 'cloud'); const w = P.w * (0.25 + r() * 0.35); const h = w * (0.35 + r() * 0.2);
        Object.assign(c.style, { width: w + 'px', height: h + 'px', left: (r() * P.w - w / 2) + 'px', top: (P.h * (0.55 + r() * 0.5) - h / 2) + 'px' });
        m.appendChild(c);
      }
    }
    return m;
  }

  // ---------- components ----------
  const C = {};
  C.terminal = (f, d, c) => {
    const card = el('div', 'card term', `<div class="bar"><i></i><i></i><i></i><span>${esc(d.path || '~')}</span></div>`);
    const body = el('div', 'tb'); card.appendChild(body); f.appendChild(card); pop(card, c.t0);
    const cur = el('span', 'cursor');
    d.lines.forEach((ln, k) => {
      const row = el('div', 'tl' + (ln.cmd ? '' : ' out')); body.appendChild(row);
      if (ln.cmd) {
        row.innerHTML = '<span class="pr">$</span> '; const tx = el('span', 'type'); tx.textContent = ln.text; row.appendChild(tx);
        typeW(tx, ln.text.length, c.cue(k));
      } else { row.textContent = ln.text; tl.fromTo(row, { opacity: 0 }, { opacity: 1, duration: D(0.3) }, c.cue(k)); }
    });
    (body.lastChild || body).appendChild(cur); blink(cur, c.t0, c.end);
  };
  C.question = (f, d, c) => {
    const card = el('div', 'card question', `<div class="label">${esc(d.label || 'Interview · question')}</div>`);
    const q = el('div', 'q', plain(d.text).split(/\s+/).map((w) => `<span>${esc(w)}</span>`).join(' '));
    const ans = el('div', 'ans', '&gt;&nbsp;'); const cur = el('span', 'cursor'); ans.appendChild(cur);
    card.append(q, ans); f.appendChild(card); pop(card, c.t0);
    tl.fromTo(q.children, { opacity: 0, y: 10 }, { opacity: 1, y: 0, duration: D(0.3), stagger: POST ? 0 : 0.12 }, c.t0 + 0.3);
    blink(cur, c.t0, c.end);
  };
  C.checklist = (f, d, c) => {
    const card = el('div', 'card list'); if (d.title) card.appendChild(el('div', 'label', esc(d.title)));
    d.items.forEach((it, k) => {
      const row = el('div', 'row ' + it.mark, `<div class="ico ${it.mark}">${it.mark === 'ok' ? '✓' : it.mark === 'bad' ? '✕' : '•'}</div><span>${rich(it.text)}</span>`);
      card.appendChild(row); pop(row, c.cue(k), { y: 18, x: -20 });
      tl.fromTo(row.firstChild, { scale: 0.4 }, { scale: 1, duration: D(0.35), ease: 'back.out(3)' }, c.cue(k) + 0.1);
    });
    f.appendChild(card); pop(card, c.t0 - 0.1);
  };
  C.status = (f, d, c) => {
    const card = el('div', 'card list status');
    const st = el('div', 'st', `<b>✳</b><span class="shimmer">${esc(d.text)}</span>`); card.appendChild(st);
    const rows = d.items.map((t, k) => {
      const row = el('div', 'row', `<div class="spin"></div><span>${esc(t)}</span>`); card.appendChild(row); pop(row, c.cue(k), { y: 14 });
      const ok = el('div', 'ico ok', '✓'); ok.style.display = 'none'; row.insertBefore(ok, row.firstChild);
      const nxt = k + 1 < d.items.length ? c.cue(k + 1) : c.cue(k) + 1.2;
      if (!POST) tl.to(row.querySelector('.spin'), { rotation: 360 * Math.max(1, Math.round((nxt - c.cue(k)) * 1.5)), duration: Math.max(0.3, nxt - c.cue(k)), ease: 'none' }, c.cue(k));
      tl.set(row.querySelector('.spin'), { display: 'none' }, POST ? c.cue(k) : nxt - 0.05).set(ok, { display: 'grid' }, POST ? c.cue(k) : nxt - 0.05);
      return row;
    });
    if (!POST) tl.fromTo(st.querySelector('.shimmer'), { backgroundPosition: '200% 0' }, { backgroundPosition: '-200% 0', duration: 1.6, repeat: Math.max(0, Math.floor((c.end - c.t0) / 1.6)), ease: 'none' }, c.t0);
    if (d.done) { const p = el('div', 'pill donepill', `● ${esc(d.done)}`); card.appendChild(p); pop(p, (rows.length ? c.cue(rows.length - 1) : c.t0) + (POST ? 0.1 : 1.3), { scale: 0.8 }); }
    f.appendChild(card); pop(card, c.t0 - 0.1);
  };
  C.compare = (f, d, c) => {
    const wrap = el('div', 'compare');
    const L = el('div', 'card col l', `<h3>${esc(d.left)}</h3>`); const R = el('div', 'card col r', `<h3>${esc(d.right)}</h3>`);
    wrap.append(L, R); f.appendChild(wrap); pop(L, c.t0); pop(R, c.t0 + 0.15);
    let k = 0;
    d.left_items.forEach((t) => { const r = el('div', 'row', `<div class="ico bad">✕</div><span class="mute">${esc(t)}</span>`); L.appendChild(r); pop(r, c.cue(k++), { y: 12 }); });
    d.right_items.forEach((t) => { const r = el('div', 'row', `<div class="ico ok">✓</div><span>${esc(t)}</span>`); R.appendChild(r); pop(r, c.cue(k++), { y: 12 }); });
  };
  C.flow = (f, d, c) => {
    const wrap = el('div', 'flow'); const NW = 240, WW = 170;
    d.nodes.forEach((n, k) => { if (k) wrap.appendChild(el('div', 'wire')); const nd = el('div', 'card node', esc(n)); wrap.appendChild(nd); pop(nd, c.cue(k), { y: 20 }); });
    f.appendChild(wrap);
    const cx = (k) => k * (NW + WW) + NW / 2; const last = d.nodes.length - 1;
    const x0 = cx(0) + NW / 2, x1 = cx(last) - NW / 2;
    const req = el('div', 'pk req'), rep = el('div', 'pk rep'); wrap.append(req, rep);
    req.style.marginTop = '-31px'; rep.style.marginTop = '5px'; req.style.left = rep.style.left = x0 + 'px';
    const X = (px) => px - x0;  // packets sit at x0 and move by transform
    const a = c.cue(d.nodes.length - 1) + 0.4, b = c.end - 0.4; const span = Math.max(1.2, Math.min(2.4, (b - a) / (d.fail ? 2 : 3)));
    const loops = POST ? 0 : Math.max(1, Math.floor((b - a) / span) - (d.fail ? 1 : 0));
    for (let k = 0; k < loops; k++) {
      const t = a + k * span;
      tl.fromTo(req, { x: 0, opacity: 1 }, { x: X(x1), duration: span * 0.42, ease: 'power1.inOut' }, t).set(req, { opacity: 0 }, t + span * 0.42);
      tl.fromTo(rep, { x: X(x1), opacity: 1 }, { x: 0, duration: span * 0.42, ease: 'power1.inOut' }, t + span * 0.5).set(rep, { opacity: 0 }, t + span * 0.92);
    }
    if (d.fail) {
      const t = POST ? c.t0 : a + loops * span; const mid = (x0 + x1) / 2;
      const x = el('div', 'x', '✕'); x.style.left = mid + 'px'; x.style.top = '50%'; wrap.appendChild(x);
      const cap = el('div', 'cap', esc(d.fail)); wrap.appendChild(cap);
      if (!POST) {
        tl.fromTo(req, { x: 0, opacity: 1 }, { x: X(x1), duration: span * 0.42, ease: 'power1.inOut' }, t).set(req, { opacity: 0 }, t + span * 0.42);
        tl.fromTo(rep, { x: X(x1), opacity: 1 }, { x: X(mid), duration: span * 0.25, ease: 'power1.in' }, t + span * 0.5).to(rep, { opacity: 0, scale: 0.3, duration: 0.15 }, t + span * 0.75);
      }
      const tx = POST ? t : t + span * 0.75;
      tl.fromTo(x, { opacity: 0, scale: 1.8 }, { opacity: 1, scale: 1, duration: D(0.3), ease: 'back.out(3)' }, tx);
      tl.fromTo(cap, { opacity: 0, y: 10 }, { opacity: 1, y: 0, duration: D(0.3) }, tx + 0.15);
    }
  };
  C.number = (f, d, c) => {
    const w = el('div', 'number' + (d.bad ? ' bad' : '')); const big = el('div', 'big'); w.append(big);
    if (d.label) w.appendChild(el('div', 'lbl', esc(d.label)));
    f.appendChild(w); big.textContent = d.value; pop(w, c.t0, { scale: 0.9 });
    countUp(big, d.value, c.t0 + 0.1, 1.4);
  };
  C.grid = (f, d, c) => {
    const total = Math.max(1, Math.min(1000, d.total)), marked = Math.max(0, Math.min(total, d.marked));
    const cols = total > 400 ? 40 : total > 100 ? 20 : 10; const size = cols === 40 ? 19 : cols === 20 ? 36 : 64;
    const w = el('div', 'grid'); const cells = el('div', 'cells'); cells.style.gridTemplateColumns = `repeat(${cols}, ${size}px)`;
    const all = []; for (let k = 0; k < total; k++) { const i = el('i'); i.style.width = i.style.height = size + 'px'; cells.appendChild(i); all.push(i); }
    const r = rng(total * 31 + marked); const idx = all.map((_, k) => k); for (let k = idx.length - 1; k > 0; k--) { const j = Math.floor(r() * (k + 1)); [idx[k], idx[j]] = [idx[j], idx[k]]; }
    const hot = idx.slice(0, marked).sort((a, b) => a - b).map((k) => all[k]);
    const stat = el('div', 'stat', `<b>0</b><span>/ ${total.toLocaleString('en-IN')} ${esc(d.label || '')}</span>`);
    w.append(cells, stat); f.appendChild(w);
    const span = Math.max(1, c.end - c.t0);
    const fill = POST ? 0.01 : Math.min(2.6, span * 0.35);
    tl.to(all, { backgroundColor: getComputedStyle(document.body).getPropertyValue('--accent').trim() || '#2f6bff', duration: 0.05, stagger: fill / total }, c.t0);
    const t1 = c.t0 + fill + (POST ? 0 : 0.3);
    if (hot.length) tl.to(hot, { backgroundColor: getComputedStyle(document.body).getPropertyValue('--red').trim() || '#e5484d', duration: 0.08, stagger: POST ? 0 : Math.min(2.4, span * 0.3) / hot.length }, t1);
    pop(stat, t1, { y: 20 }); countUp(stat.querySelector('b'), String(marked), t1 + 0.1, POST ? 0.2 : Math.min(2.2, span * 0.3));
  };
  C.table = (f, d, c) => {
    const card = el('div', 'card table'); if (d.title) card.appendChild(el('div', 'label', esc(d.title)));
    d.rows.forEach((r, k) => {
      const row = el('div', 'r', `<span class="k">${esc(r.k)}</span><span>${esc(r.v)}</span>`); card.appendChild(row); pop(row, c.cue(k), { y: 12 });
      if (r.hit) { tl.set(row, { className: 'r hit' }, c.cue(k) + (POST ? 0.05 : 0.6)); if (!POST) tl.fromTo(row, { scale: 1 }, { scale: 1.03, duration: 0.15, yoyo: true, repeat: 1 }, c.cue(k) + 0.6); }
    });
    f.appendChild(card); pop(card, c.t0 - 0.1);
  };
  const initials = (t) => (String(t || '').match(/[A-Za-z\u0900-\u097f]+/g) || []).slice(0, 2).map((w) => w[0].toUpperCase()).join('');
  C.messages = (f, d, c) => {
    const w = el('div', 'msgs');
    d.items.forEach((m, k) => {
      const card = el('div', 'card msg', `<div class="av">${esc(initials(m.sub) || initials(m.title) || '•')}</div><div><div class="t">${esc(m.title)}</div>${m.sub ? `<div class="s">${esc(m.sub)}</div>` : ''}</div>`);
      if (m.badge) card.appendChild(el('div', 'badge', esc(m.badge)));
      w.appendChild(card); pop(card, c.cue(k), { y: 40 });
      if (m.alert) {
        const t = c.cue(k) + (POST ? 0.05 : 0.5);
        tl.to(card, { borderColor: getComputedStyle(document.body).getPropertyValue('--red').trim(), duration: D(0.25) }, t);
        if (m.badge) tl.to(card.querySelector('.badge'), { opacity: 1, duration: D(0.2) }, t);
        if (!POST) tl.to(card, { x: -10, duration: 0.05, repeat: 5, yoyo: true }, t);
      }
    });
    f.appendChild(w);
  };
  C.comment = (f, d, c) => {
    const w = el('div', 'comment');
    const av = el('div', 'avatar', P.logo ? `<img src="${esc(P.logo)}" alt="">` : esc((P.brand || 'B').slice(0, 1).toUpperCase()));
    const prof = el('div', 'card prof'); prof.appendChild(av);
    prof.appendChild(el('div', 'who', `<b>${esc(P.handle)}</b><span>${esc(P.brand || '')}</span>`));
    prof.appendChild(el('div', 'pill follow', 'Follow'));
    const box = el('div', 'box'); const cur = el('span', 'cursor');
    const btn = el('div', 'pill btn', `Comment “${esc(d.text)}”`);
    w.append(prof, box, btn); f.appendChild(w);
    pop(prof, c.t0); pop(box, c.t0 + 0.3); typeChars(box, d.text, c.t0 + 0.8, 10); box.appendChild(cur); blink(cur, c.t0, c.end);
    pop(btn, c.t0 + (POST ? 0.3 : 0.8 + d.text.length / 10), { scale: 0.85 });
    if (!POST) tl.to(btn, { scale: 0.93, duration: 0.14, yoyo: true, repeat: 3 }, c.t0 + 1.6 + d.text.length / 10);
  };
  C.words = (f, d, c) => {
    const w = el('div', 'words'); const col = el('div', 'col'); const arrow = el('div', 'arrow', '→');
    const lines = d.items.map((t) => { const l = el('div', 'ln', rich(t)); col.appendChild(l); return l; });
    w.append(col, arrow); f.appendChild(w); pop(arrow, c.t0, { x: -20 });
    const LH = 84;
    lines.forEach((l, k) => {
      const t = POST ? c.t0 : c.cue(k);
      if (k) tl.to(col, { y: -k * LH, duration: D(0.45), ease: 'power3.inOut' }, t);
      tl.to(l, { opacity: 1, filter: 'blur(0px)', duration: D(0.35) }, t);
      if (k && !POST) tl.to(lines[k - 1], { opacity: 0.18, filter: 'blur(2px)', duration: 0.35 }, t);
    });
    if (POST) lines.forEach((l, k) => { if (k !== lines.length - 1) tl.set(l, { opacity: 0.18, filter: 'blur(2px)' }, c.t0 + 0.3); });
  };
  C.file = (f, d, c) => {
    const card = el('div', 'card file', `<div class="mark">✳</div><h3>${esc(d.title)}</h3>`);
    const lines = el('div', 'lines'); card.appendChild(lines);
    (d.lines.length ? d.lines : ['', '', '', '', '', '']).forEach((t, k) => {
      const r = t ? el('div', null, esc(t)) : el('div', 'bar'); if (!t) r.style.width = (55 + ((k * 37) % 40)) + '%'; lines.appendChild(r);
      tl.fromTo(r, { opacity: 0 }, { opacity: 1, duration: D(0.3) }, c.t0 + 0.4 + (POST ? 0 : k * 0.12));
    });
    f.appendChild(card); pop(card, c.t0, { y: 80 });
    if (!POST) tl.to(card, { y: -14, duration: 1.8, yoyo: true, repeat: Math.max(0, Math.floor((c.end - c.t0) / 1.8)), ease: 'sine.inOut' }, c.t0 + 0.6);
  };
  C.menu = (f, d, c) => {
    const card = el('div', 'card menu'); let sel = null;
    d.items.forEach((it, k) => {
      const row = el('div', 'it', `<b>${esc(it.title)}${it.isnew ? ' <span class="new">NEW</span>' : ''}</b>${it.sub ? `<span>${esc(it.sub)}</span>` : ''}`);
      card.appendChild(row); pop(row, c.t0 + (POST ? 0 : 0.2 + k * 0.08), { y: 10 }); if (it.sel) sel = row;
    });
    f.appendChild(card); pop(card, c.t0, { y: 30, scale: 0.96 });
    if (sel) {
      const ptr = el('div', 'ptr', '<svg viewBox="0 0 24 24" width="40" height="40"><path d="M4 2l15 9-7 1.6L9 20z" fill="#111" stroke="#fff" stroke-width="1.5"/></svg>');
      card.appendChild(ptr);
      const t = c.cue(0) + (POST ? 0 : 0.6);
      ptr.style.left = '560px'; ptr.style.top = '-30px';
      tl.fromTo(ptr, { x: 0, y: 0, opacity: 0 }, { x: -140, y: sel.offsetTop + 60, opacity: 1, duration: D(0.8), ease: 'power2.inOut' }, t);
      tl.set(sel, { className: 'it sel' }, t + (POST ? 0 : 0.85));
      if (!POST) tl.fromTo(ptr, { scale: 1 }, { scale: 0.85, duration: 0.1, yoyo: true, repeat: 1 }, t + 0.8);
    }
  };
  const HUES = [['#0f172a', '#334155'], ['#7c2d12', '#ea580c'], ['#1e3a8a', '#3b82f6'], ['#064e3b', '#10b981'], ['#4c1d95', '#a855f7'], ['#831843', '#ec4899']];
  C.screens = (f, d, c) => {
    const w = el('div', 'screens'); f.appendChild(w);
    const n = Math.max(3, d.items.length || 0); const cards = [];
    for (let k = 0; k < n; k++) {
      const s = el('div', 'scr'); const img = (d.imgs || [])[k];
      if (img) s.innerHTML = `<img src="${esc(img)}" alt="">`;
      else { const [a, b] = HUES[k % HUES.length]; s.innerHTML = `<div class="nav"><i></i><i></i><i></i></div><div class="hero" style="background:linear-gradient(135deg, ${a}, ${b})"><b>${esc(d.items[k] || '')}</b><span></span></div>`; }
      w.appendChild(s); cards.push(s);
    }
    const tag = el('div', 'tag'); w.appendChild(tag);
    const place = (focus, at, dur) => cards.forEach((s, k) => {
      const o = k - focus; tl.to(s, { x: o * 300, z: -Math.abs(o) * 260, rotateY: -o * 22, scale: o === 0 ? 1.12 : 0.92, zIndex: 20 - Math.abs(o), duration: D(dur), ease: 'power3.inOut' }, at);
    });
    cards.forEach((s, k) => tl.fromTo(s, { autoAlpha: 0, y: 120 }, { autoAlpha: 1, y: 0, duration: D(0.6), ease: 'power3.out' }, c.t0 + (POST ? 0 : k * 0.08)));
    place(Math.floor((n - 1) / 2), c.t0, 0.01);
    const labels = d.items.length ? d.items : [''];
    labels.forEach((t, k) => {
      const at = POST ? c.t0 + 0.1 : c.cue(k);
      if (!POST) place(Math.min(k, n - 1), at, 0.7);
      tl.set(tag, { textContent: t || ' ', autoAlpha: t ? 1 : 0 }, at + (POST ? 0 : 0.3));
      if (!POST && t) tl.fromTo(tag, { scale: 0.9 }, { scale: 1, duration: 0.3, ease: 'back.out(2)' }, at + 0.3);
    });
    if (POST) place(Math.floor((n - 1) / 2), c.t0 + 0.05, 0.01);
  };
  C.device = (f, d, c) => {
    const w = el('div', 'device'); const lid = el('div', 'lid'); const sc = el('div', 'scrn'); lid.appendChild(sc);
    if (d.img) sc.innerHTML = `<img src="${esc(d.img)}" alt="">`;
    else {
      const app = el('div', 'app', `<div class="side">${'<i></i>'.repeat(7)}</div>`); const main = el('div', 'main', `<h4>${esc(d.title)}</h4>`);
      d.rows.forEach((r, k) => { const rw = el('div', 'rw', `<i></i>${esc(r)}`); main.appendChild(rw); pop(rw, c.cue(k), { y: 14 }); });
      app.appendChild(main); sc.appendChild(app);
    }
    w.append(lid, el('div', 'base')); f.appendChild(w);
    tl.fromTo(w, { autoAlpha: 0, y: 90, scale: 0.92, rotateX: 12, transformPerspective: 1600 }, { autoAlpha: 1, y: 0, scale: 1, rotateX: 0, duration: D(0.9), ease: 'power3.out' }, c.t0);
    if (!POST) tl.to(w, { y: -12, duration: 2.2, yoyo: true, repeat: Math.max(0, Math.floor((c.end - c.t0) / 2.2)), ease: 'sine.inOut' }, c.t0 + 0.9);
    d.pills.forEach((p, k) => {
      const pill = el('div', 'side-pill', esc(p)); pill.style.left = k % 2 ? 'auto' : '-40px'; pill.style.right = k % 2 ? '-40px' : 'auto'; pill.style.top = (120 + k * 70) + 'px';
      w.appendChild(pill); pop(pill, c.t0 + 0.6 + (POST ? 0 : k * 0.5), { x: k % 2 ? 40 : -40 });
    });
  };
  C.brand = (f, d, c) => {
    const w = el('div', 'brand'); const logo = el('div', 'logo', P.logo ? `<img src="${esc(P.logo)}" alt="">` : '✳');
    const h = el('h2', null, esc(d.name || P.brand)); const tag = String(d.tagline || '').trim().split(/\s+/); const lastW = tag.pop() || '';
    const p = el('p', null, `${esc(tag.join(' '))} <em>${esc(lastW)}</em>`);
    w.append(logo, h, p); f.appendChild(w);
    tl.fromTo(logo, { autoAlpha: 0, scale: 0.3, rotation: -90 }, { autoAlpha: 1, scale: 1, rotation: 0, duration: D(0.8), ease: 'back.out(1.6)' }, c.t0);
    pop(h, c.t0 + 0.35); pop(p, c.t0 + 0.7, { y: 10 });
    tl.fromTo(p.querySelector('em'), { clipPath: 'inset(0 100% 0 0)' }, { clipPath: 'inset(0 0% 0 0)', duration: D(0.9), ease: 'power2.inOut' }, c.t0 + 1.1);
    if (!POST) tl.to(logo, { rotation: 90, duration: Math.max(1, c.end - c.t0 - 1), ease: 'none' }, c.t0 + 0.8);
  };

  // ---------- scenes ----------
  if (POST) {
    const bar = el('div', 'topbar', `<span>${esc(P.topbar || '')}</span><span>${esc(P.handle)}</span>`); root.appendChild(bar);
  } else root.appendChild(el('div', 'handle', esc(P.handle)));
  const dots = POST ? el('div', 'dots') : null; if (dots) { P.scenes.forEach(() => dots.appendChild(el('i'))); root.appendChild(dots); }
  const fits = [];
  P.scenes.forEach((s, i) => {
    const sc = el('section', `scene ${s.visual ? '' : 'novis'} ${plain(s.title).trim() || !s.visual ? '' : 'notitle'} kind-${s.kind || 'beat'} mood-${s.mood || 'base'}`);
    if (s.mood === 'dark' || s.mood === 'sky') sc.appendChild(moodLayer(s.mood, i));
    const head = el('div', 'head');
    if (s.kicker) head.appendChild(el('div', 'kicker', esc(s.kicker)));
    const title = el('h1', 'title', words(s.title)); head.appendChild(title);
    if (s.body) head.appendChild(el('p', 'body', rich(s.body)));
    sc.appendChild(head);
    if (s.kind === 'cover' && POST) sc.appendChild(el('div', 'swipe', 'Swipe →'));
    root.appendChild(sc);
    const a = s.start, b = s.end, last = i === P.scenes.length - 1;
    if (POST) { tl.set(sc, { autoAlpha: 1 }, a); if (!last) tl.set(sc, { autoAlpha: 0 }, b); }
    else {
      tl.fromTo(sc, { autoAlpha: 0, filter: 'blur(14px)', scale: 1.02 }, { autoAlpha: 1, filter: 'blur(0px)', scale: 1, duration: 0.45, ease: 'power2.out' }, a);
      if (!last) tl.to(sc, { autoAlpha: 0, filter: 'blur(14px)', scale: 0.98, duration: 0.3, ease: 'power2.in' }, b - 0.3);
    }
    if (dots) { tl.set(dots.children[i], { className: 'on' }, a); if (!last) tl.set(dots.children[i], { className: '' }, b); }
    const kick = head.querySelector('.kicker'); if (kick) pop(kick, a + 0.05, { y: 12 });
    tl.fromTo(title.querySelectorAll('.w'), { opacity: 0, y: 22, filter: 'blur(12px)' },
      { opacity: 1, y: 0, filter: 'blur(0px)', duration: D(0.5), stagger: POST ? 0 : Math.min(0.09, 0.9 / Math.max(1, title.querySelectorAll('.w').length)), ease: 'power3.out' }, a + 0.12);
    const body = head.querySelector('.body'); if (body) pop(body, a + 0.3, { y: 12 });
    if (s.visual && C[s.visual.type]) {
      const stage = el('div', 'stage'); const fit = el('div', 'fit'); stage.appendChild(fit); sc.appendChild(stage);
      const cues = s.cues || []; const t0 = a + (POST ? 0.15 : 0.5);
      const ctx = { t0, end: b, cue: (k) => (k < cues.length ? cues[k] : (cues.length ? cues[cues.length - 1] + (k - cues.length + 1) * 0.5 : t0 + k * 0.5)) };
      C[s.visual.type](fit, s.visual, ctx); fits.push([stage, fit]);
    }
  });
  if (!POST) tl.set({}, {}, P.end);
  else tl.set({}, {}, P.end);

  function refit() {  // scale each visual to its stage (cards are designed ~900 px wide)
    fits.forEach(([stage, fit]) => {
      const s = Math.min(1.3, stage.clientWidth / Math.max(1, fit.scrollWidth), stage.clientHeight / Math.max(1, fit.scrollHeight));
      fit.style.transform = `translate(-50%, -50%) scale(${s.toFixed(4)})`;
    });
  }
  refit();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(refit);
  window.__timelines = window.__timelines || {};
  window.__timelines['root'] = tl;
})();
