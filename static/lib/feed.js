/* Shared client for the collector.
 *
 * The views only consume: they open /ws, receive readings and draw. They never
 * contact a machine themselves.
 *
 * Three rules every view follows:
 *   node.passive === true  -> never contacted. Draw it plain.
 *   node.proc == null      -> NOT SAMPLED. Never draw it as idle or zero.
 *   edge.rtt_ms == null    -> NOT SAMPLED. Never draw it as 0 ms.
 */
(function (global) {
  'use strict';

  function NetvizFeed(opts) {
    opts = opts || {};
    this.onTick = opts.onTick || function () {};
    this.onSelect = opts.onSelect || function () {};
    this.last = null;
    this.selected = null;   // the machine picked in any open view
    this._sock = null;
    this._retry = 0;
    this._buf = [];         // history for the replay slider
    this._bufMax = 300;
    this._scrub = null;
  }

  NetvizFeed.prototype._status = function (s) {
    var el = document.getElementById('state');
    if (!el) return;
    el.className = s;
    document.getElementById('state-t').textContent = s;
  };

  NetvizFeed.prototype.connect = function () {
    var self = this;
    var url = (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws';
    this._status(this._retry ? 'reconnecting' : 'connecting');
    var s = this._sock = new WebSocket(url);

    s.onopen = function () { self._retry = 0; self._status('live'); };

    s.onmessage = function (ev) {
      var m;
      try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (!m) return;

      if (m.type === 'select') {
        self.selected = m.selected == null ? null : m.selected;
        self.onSelect(self.selected);
        return;
      }

      self.last = m;
      self._buf.push(m);
      if (self._buf.length > self._bufMax) self._buf.shift();
      // while paused, keep recording but leave the frozen frame alone
      if (self._scrub && self._scrub.paused) {
        self._scrub.rng.max = Math.max(0, self._buf.length - 1);
        return;
      }
      self.onTick(m);
    };

    s.onclose = function () {
      self._status('reconnecting');
      self._retry = Math.min(self._retry + 1, 6);
      setTimeout(function () { self.connect(); }, 500 * self._retry);
    };
    s.onerror = function () { s.close(); };
  };

  /* A click in any view updates it at once, then goes through the collector to
     every other open view, so all three act as one instrument. */
  NetvizFeed.prototype.select = function (id) {
    this.selected = id == null ? null : id;
    this.onSelect(this.selected);
    if (this._sock && this._sock.readyState === 1) {
      this._sock.send(JSON.stringify({ select: this.selected }));
    }
  };

  /* Pause and slide back through the last 10 minutes. */
  NetvizFeed.prototype.mountScrubber = function (id) {
    var self = this, el = document.getElementById(id);
    if (!el) return;
    var st = document.createElement('style');
    st.textContent =
      '.nv-scrub{display:flex;align-items:center;gap:8px;margin-top:8px;font:11px/1.4 ui-monospace,monospace}' +
      '.nv-scrub button{background:#141a24;border:1px solid #2a3343;color:#eaedf3;border-radius:7px;' +
      'padding:4px 9px;cursor:pointer;white-space:nowrap;font:inherit}' +
      '.nv-scrub button:hover{border-color:#38e1c4}' +
      '.nv-scrub input{flex:1;min-width:60px;width:60px;accent-color:#38e1c4}' +
      '.nv-scrub .lab{color:#8b94a8;min-width:58px;text-align:right}';
    document.head.appendChild(st);
    el.classList.add('nv-scrub');
    el.innerHTML =
      '<button type="button">❚❚ replay</button>' +
      '<input type="range" aria-label="Replay position" min="0" max="0" value="0" disabled>' +
      '<span class="lab">live</span>';
    var btn = el.querySelector('button'), rng = el.querySelector('input'), lab = el.querySelector('.lab');
    this._scrub = { paused: false, rng: rng, lab: lab };
    // start with the collector's history, so there's something to slide through
    fetch('/replay?n=' + this._bufMax).then(function (r) { return r.json(); }).then(function (old) {
      if (!Array.isArray(old)) return;
      var first = self._buf.length ? self._buf[0].tick : Infinity;
      self._buf = old.filter(function (t) { return t.tick < first; }).concat(self._buf).slice(-self._bufMax);
    }).catch(function () {});
    btn.onclick = function () {
      if (self._scrub.paused) {
        self._scrub.paused = false; rng.disabled = true;
        btn.textContent = '❚❚ replay'; lab.textContent = 'live';
        if (self.last) self.onTick(self.last);
      } else {
        self._scrub.paused = true; rng.disabled = false;
        rng.max = Math.max(0, self._buf.length - 1); rng.value = rng.max;
        btn.textContent = '▶ live'; self._renderScrub(Number(rng.value));
      }
    };
    rng.oninput = function () { self._renderScrub(Number(rng.value)); };
  };

  NetvizFeed.prototype._renderScrub = function (i) {
    var t = this._buf[i];
    if (!t) return;
    this._scrub.lab.textContent = String(t.ts || '').slice(11, 19) || 'tick ' + t.tick;
    this.onTick(t);
  };

  /* ── wording, shared so every view says things the same way ── */

  /* Machine names can come from outside, so escape them before they go in HTML. */
  NetvizFeed.esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };

  NetvizFeed.rate = function (n) {
    if (n == null) return '—';
    var u = ['B', 'K', 'M', 'G', 'T'], i = 0;
    n = Number(n);
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (n < 10 && i > 0 ? n.toFixed(1) : Math.round(n)) + u[i] + '/s';
  };

  NetvizFeed.rtt = function (ms) { return ms == null ? 'not sampled' : ms.toFixed(1) + 'ms'; };

  NetvizFeed.procLabel = function (node) {
    if (node.passive) return 'passive, never contacted';
    if (!node.proc) return 'not sampled';
    if (!node.proc.ok) return 'sample failed';
    return node.proc.total + ' total · ' + node.proc.rows.length + ' shown';
  };

  /* The same name always gets the same color. */
  NetvizFeed.hash = function (s) {
    var h = 0;
    s = String(s || '');
    for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
    return Math.abs(h);
  };

  NetvizFeed.PALETTE = ['#38e1c4', '#5b8dd9', '#ffb454', '#d86fa8', '#8a7bd8',
                        '#67c96b', '#e2705f', '#4fb3c4', '#c9a227', '#9aa7b8'];

  NetvizFeed.colorFor = function (s) {
    return NetvizFeed.PALETTE[NetvizFeed.hash(s) % NetvizFeed.PALETTE.length];
  };

  global.NetvizFeed = NetvizFeed;
})(window);
