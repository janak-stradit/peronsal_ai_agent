/* The soft giant comes alive: its eyes follow the pointer, it waves when tapped, giggles, and likes being held.
   It says things in a small bubble only; nothing here talks to the server. Without this file it is a still picture. */
(function () {
  var calm = matchMedia('(prefers-reduced-motion: reduce)'), all = [], body = document.body;
  var name = body.dataset.helper || '', person = body.dataset.person || body.dataset.name || '';
  var LINES = {
    happy: [['wave', 'Hi' + (person ? ' ' + person : '') + '!'], ['glad', 'Hehe, that tickles!'], ['wave', name ? "I'm " + name + '.' : "I'm your helper."], ['glad', "I'm here if you need me."]],
    work: [['', "I'm on it."], ['', 'Nearly there.']],
    sorry: [['', "I'm sorry about that."], ['', "Let's try again."]],
    sleep: [['awake', "Oh! I'm awake."], ['awake', 'Five more minutes?']]
  };
  if (body.dataset.wish) LINES.happy.unshift(['wave', body.dataset.wish]);
  function load(like, pose) { var i = new Image(); i.src = like.replace(/[\w-]+\.webp$/, pose + '.webp'); return i; }   // in the same clothes

  function setUp(el) {
    var g = { el: el, img: el.querySelector('img'), mood: el.dataset.mood, n: 0, timers: [] };
    all.push(g);
    if (el.closest('button, label')) return;                  // in Talk the whole picture is a button already
    var tap = document.createElement('button'), bubble = document.createElement('span'), held = null, was = false;
    tap.type = 'button'; tap.className = 'giant-tap'; tap.setAttribute('aria-label', 'Say hi to ' + (name || 'your helper'));
    bubble.className = 'giant-says'; bubble.setAttribute('role', 'status');
    el.removeAttribute('aria-hidden'); el.append(tap, bubble);
    var still = g.img.src, waves = null;
    if (g.mood === 'happy') addEventListener('load', function () { waves = [load(still, 'wave'), load(still, 'wave2')]; });

    function rest() { g.timers.forEach(clearTimeout); g.timers = []; g.img.src = still; el.classList.remove('glad', 'awake', 'squish', 'held'); bubble.textContent = ''; }
    function later(ms, f) { g.timers.push(setTimeout(f, ms)); }
    function act(how, words, ms) {
      rest(); void el.offsetWidth;                     // so the same movement can start again
      bubble.textContent = words; el.classList.add('squish');
      if (how === 'glad' || how === 'awake') el.classList.add(how);
      if (how === 'wave' && waves && waves[0].complete && waves[1].complete) {
        (calm.matches ? [0] : [0, 1, 0, 1, 0, 1, 0]).forEach(function (k, i) { later(i * 190, function () { g.img.src = waves[k].src; }); });
      }
      later(ms || 2400, rest);
    }
    tap.addEventListener('click', function () {
      if (was) { was = false; return; }
      var lines = LINES[g.mood] || LINES.happy, l = lines[g.n++ % lines.length]; act(l[0], l[1]);
    });
    tap.addEventListener('pointerdown', function () { was = false; held = setTimeout(function () { was = true; act('glad', 'Aww, a hug!', 60000); el.classList.add('held'); }, 550); });
    ['pointerup', 'pointercancel', 'pointerleave'].forEach(function (t) { tap.addEventListener(t, function () {
      clearTimeout(held); if (was) { g.timers.forEach(clearTimeout); g.timers = []; later(900, rest); } if (t !== 'pointerup') was = false; }); });
    tap.addEventListener('contextmenu', function (e) { e.preventDefault(); });   // holding on a phone
  }

  // ---- where it looks
  var at = null, waiting = false, seen = 0;
  function look(g, x, y) { g.el.style.setProperty('--lx', x.toFixed(2) + 'px'); g.el.style.setProperty('--ly', y.toFixed(2) + 'px'); }
  function follow() {
    waiting = false; seen = Date.now();
    all.forEach(function (g) {
      var r = g.el.getBoundingClientRect(); if (!r.width) return;
      var dx = at[0] - (r.left + r.width / 2), dy = at[1] - (r.top + r.height * .19), far = Math.hypot(dx, dy) || 1, k = Math.min(1, far / 160);
      look(g, dx / far * 4 * k, dy / far * 3.2 * k);
    });
  }
  function moved(e) { if (calm.matches) return; at = [e.clientX, e.clientY]; if (!waiting) { waiting = true; requestAnimationFrame(follow); } }
  addEventListener('pointermove', moved, { passive: true }); addEventListener('pointerdown', moved, { passive: true });
  setInterval(function () {                             // nobody near: it looks around by itself
    if (calm.matches || document.hidden || Date.now() - seen < 5000) return;
    var x = Math.random() < .5 ? 0 : Math.random() * 7 - 3.5, y = x ? Math.random() * 3 - 1.5 : 0; all.forEach(function (g) { look(g, x, y); });
  }, 2600);

  document.querySelectorAll('.giant').forEach(setUp);
})();
