/* What is shown next to an answer (screens.py): weather, news to tap, prices, scores, a player, a comparison, steps, a quiz, a game, phrases, a story's title, and the giant's look.
   Steps, a quiz and the player are gone through here, by tapping or by saying "next", so that it doesn't take a trip to the AI each time.
   Screens.start({ask, step, phrase, play}) is told what to do when somebody taps; Screens.about() is what the AI is told is on the screen. */
(function () {
  var box = document.getElementById('screen'), body = document.body, now = null, at = 0, on = {}, lang = 'en';
  var fresh = true, unread = false, good = 0, verdict = '', wants = false, ready = false;   // unread: to be read out after the answer. wants: it should be playing as soon as it can
  function el(tag, text, cls) { var e = document.createElement(tag); if (text !== undefined && text !== null) e.textContent = text; if (cls) e.className = cls; return e; }
  function icon(path) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS(s.namespaceURI, 'path');
    s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true'); p.setAttribute('d', path); s.append(p); return s;
  }
  function button(text, cls, act) { var b = el('button', text, cls); b.type = 'button'; b.addEventListener('click', act); return b; }
  var CLOUD = 'M7 17a4 4 0 0 1 .5-8 5.5 5.5 0 0 1 10.6 1.6A3.3 3.3 0 0 1 17.5 17z', SKY = [
    [/thunder|storm/i, CLOUD + 'M12 14l-2 4h3l-2 4', 'rainy'], [/snow|sleet|ice|hail/i, CLOUD + 'M8 21h.01M12 20h.01M16 21h.01', 'cloudy'],
    [/rain|shower|drizzle/i, 'M7 14a4 4 0 0 1 .5-8 5.5 5.5 0 0 1 10.6 1.6A3.3 3.3 0 0 1 17.5 14zM8 17l-1 3M12.5 17l-1 3M17 17l-1 3', 'rainy'], [/fog|mist|haze/i, 'M4 9h16M6 13h12M4 17h16', 'cloudy'],
    [/partly|mainly|mostly/i, 'M8 5V3M3.5 7.5 2 6.600M12.5 7.500l1.5-.9M5 12a4 4 0 0 1 6.5-3.500M9 19a3.5 3.5 0 0 1 .4-7 4.8 4.8 0 0 1 9.2 1.400A2.9 2.9 0 0 1 18 19z', 'fair'],
    [/cloud|overcast/i, CLOUD, 'cloudy'], [/./, 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.4 1.400M17.6 17.6 19 19M5 19l1.4-1.400M17.6 6.4 19 5', 'sunny']];
  function sky(words) { return SKY.find(function (s) { return s[0].test(words || 'clear'); }); }
  function day(date, i) {
    var d = new Date(date + 'T12:00:00'); if (isNaN(d)) return '';
    try { return new Intl.DateTimeFormat(lang, { weekday: 'short' }).format(d); } catch (e) { return d.toDateString().slice(0, 3); }
  }

  function toApp(s) { var a = el('a', (s.searched ? 'Open in ' : 'Open ') + s.app, 'btn-line'); a.href = s.link; a.target = '_blank'; a.rel = 'noopener noreferrer'; return a; }
  var DRAW = {
    weather: function (s) {
      var top = el('div', null, 'wx-now'), words = el('div'), days = el('ul', null, 'wx-days');
      box.classList.add(sky(s.condition)[2]);
      words.append(el('h2', s.title.split(',')[0]), el('p', s.condition + (s.feels !== null && Math.abs(s.feels - s.now) > 1 ? ', feels like ' + s.feels + '°' : '')));
      top.append(icon(sky(s.condition)[1]), words, el('b', s.now + '°'));
      s.days.forEach(function (d, i) {
        var li = el('li'); li.append(el('span', day(d.date, i)), icon(sky(d.condition)[1]), el('b', d.max + '°'), el('small', d.min + '°'), el('small', d.rain === null ? '' : d.rain + '%', 'wet'));
        li.setAttribute('aria-label', day(d.date, i) + ': ' + d.condition + ', ' + d.min + ' to ' + d.max + ' degrees' + (d.rain === null ? '' : ', ' + d.rain + '% chance of rain')); days.append(li);
      });
      box.append(top, days);
      if (s.by === 'Open-Meteo') { var by = el('p', 'Weather data by ', 'by'), a = el('a', 'Open-Meteo.com'); a.href = 'https://open-meteo.com/'; a.target = '_blank'; a.rel = 'noopener noreferrer'; by.append(a); box.append(by); }
    },
    news: function (s) {
      var list = el('ul', null, 'nw');
      s.items.forEach(function (n) {
        var li = el('li'), b = button('', 'nw-ask', function () { on.ask('Tell me more about this: ' + n.title, n.title); });
        b.append(el('b', n.title)); b.setAttribute('aria-label', 'Tell me more: ' + n.title); li.append(b);
        if (/^https?:\/\//.test(n.url)) { var a = el('a', n.source || 'Read it'); a.href = n.url; a.target = '_blank'; a.rel = 'noopener noreferrer'; li.append(a); }
        list.append(li);
      });
      box.append(el('h2', s.title), list);
    },
    open: function (s) {   // they order and pay in that app
      box.append(el('h2', s.title), el('p', (s.searched ? '' : 'Search for it there. ') + 'You choose, order and pay in ' + s.app + '. Check the address there first.', 'st-at'), toApp(s));
    },
    food: function (s) {   // what can be ordered. The names come from outside: only ever shown as text
      box.append(el('h2', s.title)); if (s.practice) box.append(el('p', 'Practice: made-up food, and nothing is really ordered.', 'st-at'));
      var list = el('ul', null, 'nw');
      s.items.forEach(function (d) { var li = el('li'), b = button('', 'nw-ask', function () { on.ask('Order number ' + d.number, d.name); }); b.append(el('b', d.number + '. ' + d.name), el('span', '\u20b9' + d.price + ', ' + d.place)); li.append(b, el('small', (d.veg ? 'Veg' : 'Not veg') + (d.rating ? '. Rated ' + d.rating : ''))); list.append(li); });
      box.append(list, el('p', 'For real food:', 'st-at'), toApp(s.real));
    },
    mail: function (s) {   // the list, or one mail. Written by strangers: only ever shown as text
      box.append(el('h2', s.title));
      if (s.items) {
        var list = el('ul', null, 'nw');
        s.items.forEach(function (m, i) { var li = el('li'), b = button('', 'nw-ask', function () { on.ask('Read mail number ' + (i + 1), m.about); }); b.append(el('b', (i + 1) + '. ' + m.who + (m.unread ? ' (new)' : '')), el('span', m.about)); li.append(b, el('small', m.when)); list.append(li); });
        box.append(list); return;
      }
      box.append(el('p', (s.who ? s.who + ', ' : '') + s.email + '. ' + s.when, 'st-at'), el('p', s.text || "I can't show the text of this one.", 'ml-text'));
      var a = el('a', 'Open in ' + (s.app || 'Gmail'), 'btn-line'); a.href = s.link; a.target = '_blank'; a.rel = 'noopener noreferrer'; box.append(a);
    },
    compare: function (s) {
      var t = el('table'), head = el('tr'), rows = el('tbody'), top = el('thead');
      head.append(el('td')); s.names.forEach(function (n) { var h = el('th', n); h.scope = 'col'; head.append(h); }); top.append(head);
      s.rows.forEach(function (r) { var tr = el('tr'), h = el('th', r[0]); h.scope = 'row'; tr.append(h); r.slice(1).forEach(function (c) { tr.append(el('td', c)); }); rows.append(tr); });
      t.append(top, rows); box.append(el('h2', s.title), t);
    },
    steps: function (s) {
      var row = el('div', null, 'st-do'), back = button('Back', 'btn-line', function () { move(-1); on.step(s.steps[at]); }), next = button(at === s.steps.length - 1 ? 'Done' : 'Next', 'btn-main', function () {
        if (at === s.steps.length - 1) { hide(); return; } move(1); on.step(s.steps[at]); });
      back.disabled = !at; row.append(back, next);
      box.append(el('h2', s.title || 'Step by step'), el('p', 'Step ' + (at + 1) + ' of ' + s.steps.length, 'st-at'), el('p', s.steps[at], 'st-now'), row);
    },
    story: function (s) { box.append(el('h2', s.title)); },
    quiz: function (s) {
      var q = s.asks[at], list = el('div', null, 'qz');
      box.append(el('h2', s.title));
      if (verdict) { var v = el('p', verdict, 'qz-said'); v.setAttribute('role', 'status'); box.append(v); }
      if (!q) { box.append(el('p', good + ' / ' + s.asks.length, 'qz-end')); return; }
      q.options.forEach(function (o, i) { var b = button('', 'qz-pick', function () { on.step(pick(i)); }); b.append(el('b', 'ABCDE'[i]), el('span', o)); list.append(b); });
      box.append(el('p', (at + 1) + ' / ' + s.asks.length, 'st-at'), el('p', q.ask, 'st-now'), list);
    },
    practice: function (s) {
      var list = el('ul', null, 'nw');
      s.phrases.forEach(function (p) {
        var li = el('li'), b = button('', 'nw-ask ph', function () { on.phrase(p[0], s.lang); }), words = el('b', p[0]); words.lang = s.lang;
        b.append(words, icon('M5 9v6h4l5 4V5L9 9zM17 9a4 4 0 0 1 0 6')); b.setAttribute('aria-label', 'Hear: ' + p[0]); li.append(b, el('small', p[1])); list.append(li);
      });
      box.append(el('h2', s.title), list);
    },
    game: function (s) {
      if (s.game !== 'xo') return other(s);
      var grid = el('div', null, 'xo'), won = Game.line(board), end = Game.over(board);
      board.forEach(function (x, i) {
        var b = button(x || String(i + 1), x ? 'xo-' + x : '', function () { on.step(put(i)); });
        b.disabled = !!x || !!end; if (won && won.indexOf(i) >= 0) b.classList.add('xo-won');
        b.setAttribute('aria-label', 'Square ' + (i + 1) + (x ? ': ' + x : ', free')); grid.append(b);
      });
      box.append(el('h2', s.title), el('p', verdict || mine(MOVE), 'st-at'), grid);
      levels(s, end);
    },
    shares: function (s) {
      var n = function (x, most) { try { return new Intl.NumberFormat(lang, { maximumFractionDigits: most }).format(x); } catch (e) { return String(x); } };
      var day_ = new Date(s.day + 'T12:00:00'), up = s.change > 0, flat = !s.change;
      box.append(el('h2', s.title), el('p', s.symbol, 'st-at'), el('p', money(s.price, s.currency), 'sh-now'));
      if (s.change !== null && s.percent !== null) box.append(el('p', (flat ? '' : up ? '▲ ' : '▼ ') + n(s.change, 2) + ' (' + n(s.percent, 2) + '%)', flat ? '' : up ? 'sh-up' : 'sh-down'));
      box.append(el('p', 'Last trading day' + (isNaN(day_) ? '' : ', ' + day_.toLocaleDateString(lang, { day: 'numeric', month: 'short' })) + '. From ' + s.by, 'by'));
    },
    trains: function (s) {
      var list = el('ul', null, 'nw tr');
      s.items.forEach(function (t) {
        var li = el('li'), b = button('', 'nw-ask', function () { on.ask('Which stops does train ' + t.number + ' have?', t.number + ' ' + t.name); }), times = el('span', null, 'tr-time');
        times.append(el('b', t.leaves), el('i', Math.floor(t.takes / 60) + ' h ' + t.takes % 60 + ' min'), el('b', t.arrives));
        b.append(times, el('span', t.from + ' → ' + t.to), el('small', t.number + ' ' + t.name), el('small', t.days ? t.days.charAt(0).toUpperCase() + t.days.slice(1) : 'Check which days it runs', t.days ? '' : 'tr-ask'));
        b.setAttribute('aria-label', t.number + ' ' + t.name + ', leaves ' + t.from + ' at ' + t.leaves + ', reaches ' + t.to + ' at ' + t.arrives + '. Show its stops'); li.append(b); list.append(li);
      });
      box.append(el('h2', s.title), list);
      if (s.count > s.items.length) box.append(el('p', 'The first ' + s.items.length + ' of ' + s.count + '. Tell me a time to see others.', 'st-at'));
      railway();
    },
    train: function (s) {
      var list = el('ol', null, 'tr-stops');
      s.stops.forEach(function (x, i) { var li = el('li'); li.append(el('b', x.arrives || x.leaves), el('span', x.name)); if (x.day > 1 && (!i || s.stops[i - 1].day !== x.day)) li.append(el('small', 'Day ' + x.day)); list.append(li); });
      box.append(el('h2', s.title), el('p', s.days ? 'Starts ' + (s.days === 'every day' ? s.days : 'on ' + s.days) : 'Check which days it runs', 'st-at'), list); railway();
    },
    movies: function (s) {
      var list = el('ul', null, 'nw');
      s.items.forEach(function (m, i) {
        var li = el('li'); li.append(el('b', m.title + (m.year ? ' (' + m.year + ')' : '')), el('small', (m.kind === 'tv' ? 'Series' : 'Film') + (m.rating ? ' · ' + m.rating + ' / 10' : '')));
        if (i === 0 && m.where && m.where.length) li.append(el('span', 'Stream: ' + m.where.join(', '), 'sc-in'));
        if (i === 0 && m.buy && m.buy.length) li.append(el('span', 'Rent or buy: ' + m.buy.join(', '), 'sc-in')); list.append(li);
      });
      box.append(el('h2', s.title), list, el('p', 'Where to watch (' + s.region + ') is from JustWatch. This product uses the TMDB API but is not endorsed or certified by TMDB.', 'by'));
    },
    scores: function (s) {
      var list = el('ul', null, 'nw');
      s.items.forEach(function (m) {
        var li = el('li'); li.append(el('b', m.title)); m.innings.forEach(function (i) { li.append(el('span', i, 'sc-in')); });
        li.append(el('small', (m.live ? 'Live. ' : '') + m.status)); list.append(li);
      });
      box.append(el('h2', s.title), list, el('p', 'From ' + s.by, 'by'));
    },
    player: function (s) {
      var v = s.items[at], row = el('div', null, 'st-do'), a = el('a', 'Open YouTube', 'btn-line'); a.href = s.more; a.target = '_blank'; a.rel = 'noopener noreferrer';
      box.append(el('h2', v ? v.title : s.title));
      if (v) {
        box.append(el('p', v.by, 'st-at')); ready = false;
        box.append(Player.make(v.id, v.title, function (what) {
          if (what === 'ready') { ready = true; if (wants) Player.play(); return; }
          if (what === 'refused') { var w = wants; if (at < s.items.length - 1) { at++; draw(); wants = w; } else on.play('ended'); return; }   // its owner doesn't allow it here: the next one
          on.play(what);
        }));
        if (s.items.length > 1) { var next = button('Next', 'btn-main', function () { go(1); on.play('wanted'); }); next.disabled = at === s.items.length - 1; row.append(next); }
      }
      row.append(a); box.append(row);
    }
  };
  function levels(s, end) {
    var row = el('div', null, 'st-do'), names = { easy: 'Easy', normal: 'Normal', hard: 'Hard' };
    Object.keys(names).forEach(function (l) { var b = button(names[l], l === s.level ? 'btn-main' : 'btn-line', function () { s.level = l; on.step(deal()); }); b.setAttribute('aria-pressed', String(l === s.level)); row.append(b); });
    if (end) box.append(button('Play again', 'btn-main xo-again', function () { on.step(deal()); }));
    box.append(row);
  }
  function svg(tag, has, text) { var e = document.createElementNS('http://www.w3.org/2000/svg', tag); Object.keys(has).forEach(function (k) { e.setAttribute(k, has[k]); }); if (text) e.textContent = text; return e; }
  function snakesBoard(g) {   // six by six, 1 at the bottom left, every other row running back
    var b = svg('svg', { viewBox: '0 0 60 60', 'class': 'sl', role: 'img', 'aria-label': 'Board of ' + g.LAST + ' squares. You are on ' + g.at.X + ', I am on ' + g.at.O });
    function mid(n) { var r = Math.floor((n - 1) / 6), c = (n - 1) % 6; return [(r % 2 ? 5 - c : c) * 10 + 5, 55 - r * 10]; }
    for (var n = 1; n <= g.LAST; n++) { var p = mid(n); b.append(svg('rect', { x: p[0] - 5, y: p[1] - 5, width: 10, height: 10, 'class': n === g.LAST ? 'sl-end' : n % 2 ? 'sl-a' : 'sl-b' })); }
    Object.keys(g.JUMPS).forEach(function (from) {
      var a = mid(+from), z = mid(g.JUMPS[from]), dx = z[0] - a[0], dy = z[1] - a[1], far = Math.hypot(dx, dy), sx = -dy / far, sy = dx / far;   // s: sideways
      function on_(t, side) { return (a[0] + dx * t + sx * side).toFixed(2) + ' ' + (a[1] + dy * t + sy * side).toFixed(2); }
      if (g.JUMPS[from] > +from) {
        var d = 'M' + on_(0, 1.5) + 'L' + on_(1, 1.5) + 'M' + on_(0, -1.5) + 'L' + on_(1, -1.5);
        for (var k = 1, many = Math.round(far / 3.2); k < many; k++) d += 'M' + on_(k / many, 1.5) + 'L' + on_(k / many, -1.5);
        b.append(svg('path', { d: d, 'class': 'sl-up' }));
      } else {
        b.append(svg('path', { d: 'M' + on_(0, 0) + 'C' + on_(0.2, 4) + ' ' + on_(0.35, 4) + ' ' + on_(0.5, 0) + 'S' + on_(0.8, -4) + ' ' + on_(1, 0), 'class': 'sl-down' }), svg('circle', { cx: a[0], cy: a[1], r: 1.9, 'class': 'sl-head' }));
        [-0.7, 0.7].forEach(function (e) { var at_ = on_(0, e).split(' '); b.append(svg('circle', { cx: at_[0], cy: at_[1], r: 0.45, fill: '#fff' })); });
      }
    });
    for (n = 1; n <= g.LAST; n++) { p = mid(n); b.append(svg('text', { x: p[0] - 4.3, y: p[1] - 1.9 }, String(n))); }   // over the snakes
    ['X', 'O'].forEach(function (who) { if (!g.at[who]) return; var p = mid(g.at[who]), both = g.at.X === g.at.O; b.append(svg('circle', { cx: p[0] + (both ? who === 'X' ? -2.2 : 2.2 : 0), cy: p[1] + 1, r: 2.7, 'class': 'sl-' + who })); });
    return b;
  }
  function other(s) {   // the games of games.js
    var g = Games[s.game], area;
    box.append(el('h2', s.title), el('p', verdict, 'st-at'));
    if (s.game === 'four') {
      area = el('div', null, 'c4');
      for (var c = 0; c < 7; c++) (function (c) {
        var b = button('', '', function () { on.step(put(c)); }), free = 0;
        for (var k = Games.cells - 1; k >= 0; k--) { var i = c * Games.cells + k, x = g.board[i]; if (!x) free++; b.append(el('i', null, (x ? 'c4-' + x : '') + (g.won && g.won.indexOf(i) >= 0 ? ' c4-won' : i === g.last ? ' c4-last' : ''))); }
        b.append(el('span', String(c + 1))); b.disabled = !free || !!g.end; b.setAttribute('aria-label', 'Column ' + (c + 1) + ', ' + free + ' free'); area.append(b);
      })(c);
    } else if (s.game === 'hands') {
      area = el('div', null, 'rps');
      ['✊', '✋', '✌️'].forEach(function (sign, i) {
        var b = button('', g.yours === i ? 'rps-you' : '', function () { on.step(put(i)); }), me = el('b', sign); me.setAttribute('aria-hidden', 'true');
        b.append(me, el('span', mine(g.HANDS[i]))); if (g.yours === i) b.append(el('small', 'You')); if (g.mine === i) b.append(el('small', 'Me')); area.append(b);
      });
    } else if (s.game === 'memory') {
      area = el('div', null, 'mc');
      g.cards.forEach(function (card, i) {
        var who = g.owner[i], open = who || i === g.first || g.shown.indexOf(i) >= 0, b = button(open ? g.PICTURES[card].sign : String(i + 1), open ? 'mc-open' + (who ? ' mc-' + who : '') : '', function () { on.step(put(i)); });
        b.disabled = !!who || !!g.end || i === g.first; b.setAttribute('aria-label', 'Card ' + (i + 1) + ', ' + (open ? mine(g.PICTURES[card].name) : 'closed') + (who ? who === 'X' ? ', yours' : ', mine' : '')); area.append(b);
      });
    } else if (s.game === 'snakes') {
      area = el('div', null, 'sl-all');
      var line = el('div', null, 'sl-row'), side = function (who, name) { var p = el('p', null, 'sl-who'); p.append(el('i', null, 'sl-dot sl-dot-' + who), el('b', name + ' ' + (g.at[who] || 'start')), el('small', g.dice[who] ? 'rolled ' + g.dice[who] : '')); return p; };
      line.append(side('X', 'You')); line.append(g.end ? button('Play again', 'btn-main xo-again', function () { on.step(deal()); }) : button('Roll', 'btn-main', function () { on.step(put(0)); })); line.append(side('O', 'Me'));
      area.append(line, snakesBoard(g));   // the button first: on a small phone the board may run past the edge
    } else {
      area = el('div', null, 'gn');
      if (!g.end) {
        var n = Math.floor((g.low + g.high) / 2), slide = el('input'), ok = button('Guess ' + n, 'btn-main', function () { on.step(put(+slide.value)); }), ends = el('div', null, 'gn-ends');
        slide.type = 'range'; slide.min = g.low; slide.max = g.high; slide.value = n; slide.setAttribute('aria-label', 'Your guess'); slide.addEventListener('input', function () { ok.textContent = 'Guess ' + slide.value; });
        ends.append(el('b', String(g.low)), el('b', String(g.high))); area.append(slide, ends, ok);
      } else area.append(el('b', String(g.secret), 'gn-was'));
      if (g.tried.length) area.append(el('small', 'Tried: ' + g.tried.join(', ')));
    }
    box.append(area, el('p', g.pairs ? 'Pairs: You ' + g.pairs.X + ' · Me ' + g.pairs.O + (wins[0] + wins[1] ? ' · Won ' + wins.join('–') : '') : 'You ' + wins[0] + ' · Me ' + wins[1], 'gm-wins'));
    if (!g.free && !g.luck) levels(s, g.end);
  }
  function railway() {
    var by = el('p', 'Planned times, printed timetable 2026. Before you go, check ', 'by'), a = el('a', 'the live status'); a.href = 'https://enquiry.indianrail.gov.in/mntes/'; a.target = '_blank'; a.rel = 'noopener noreferrer';
    by.append(a, '.'); box.append(by);
  }
  function money(x, code) {
    try { return new Intl.NumberFormat(lang, { style: 'currency', currency: code, currencyDisplay: 'narrowSymbol' }).format(x); } catch (e) { return (x + ' ' + code).trim(); }
  }
  function go(by) { at = Math.max(0, Math.min(now.items.length - 1, at + by)); draw(); wants = true; }
  function play() { wants = true; if (ready) Player.play(); }
  function pause() { wants = false; Player.pause(); }

  // ---- X and O
  var board = [], starts = 'X', wins = [0, 0];
  var MOVE = { en: "You're X. Your move!", hi: 'आप X हैं। आपकी बारी!', gu: 'તમે X છો. તમારો વારો!', mr: 'तुम्ही X आहात. तुमची पाळी!', bn: 'আপনি X। আপনার পালা!', ta: 'நீங்கள் X. உங்கள் முறை!', te: 'మీరు X. మీ వంతు!', es: 'Eres la X. ¡Te toca!', fr: 'Tu es X. À toi !', de: 'Du bist X. Du bist dran!' };
  var MINE = { en: 'I take {n}. Your turn.', hi: 'मैं {n} लेता हूँ। आपकी बारी।', gu: 'હું {n} લઉં છું. તમારો વારો.', mr: 'मी {n} घेतो. तुमची पाळी.', bn: 'আমি {n} নিলাম। আপনার পালা।', ta: 'நான் {n} எடுக்கிறேன். உங்கள் முறை.', te: 'నేను {n} తీసుకుంటాను. మీ వంతు.', es: 'Yo cojo el {n}. Te toca.', fr: 'Je prends le {n}. À toi.', de: 'Ich nehme die {n}. Du bist dran.' };
  var END = {
    X: { en: 'You win! Well played.', hi: 'आप जीत गए! बहुत बढ़िया।', gu: 'તમે જીતી ગયા! સરસ રમ્યા.', mr: 'तुम्ही जिंकलात! छान खेळलात.', bn: 'আপনি জিতেছেন! দারুণ।', ta: 'நீங்கள் வென்றீர்கள்! அருமை.', te: 'మీరు గెలిచారు! బాగా ఆడారు.', es: '¡Has ganado! Bien jugado.', fr: 'Tu as gagné ! Bien joué.', de: 'Du hast gewonnen! Gut gespielt.' },
    O: { en: 'I win this one! Say again for another round.', hi: 'इस बार मैं जीत गया! फिर से खेलें?', gu: 'આ વખતે હું જીત્યો! ફરીથી રમીએ?', mr: 'या वेळी मी जिंकलो! पुन्हा खेळूया?', bn: 'এবার আমি জিতলাম! আবার খেলবেন?', ta: 'இந்த முறை நான் வென்றேன்! மீண்டும் ஆடலாமா?', te: 'ఈసారి నేను గెలిచాను! మళ్ళీ ఆడదామా?', es: '¡Esta la gano yo! ¿Otra vez?', fr: 'Cette fois, je gagne ! Encore ?', de: 'Diesmal gewinne ich! Noch mal?' },
    '=': { en: "It's a draw! Say again for another round.", hi: 'बराबरी! फिर से खेलें?', gu: 'સરખા રહ્યા! ફરીથી રમીએ?', mr: 'बरोबरी! पुन्हा खेळूया?', bn: 'সমান সমান! আবার খেলবেন?', ta: 'சமன்! மீண்டும் ஆடலாமா?', te: 'సమం! మళ్ళీ ఆడదామా?', es: '¡Empate! ¿Otra vez?', fr: 'Égalité ! Encore ?', de: 'Unentschieden! Noch mal?' } };
  var TAKEN = { en: 'That one is taken. Pick another.', hi: 'वह भर चुका है। कोई और चुनिए।', gu: 'એ ભરાઈ ગયું છે. બીજું પસંદ કરો.', mr: 'ते भरलं आहे. दुसरं निवडा.', bn: 'ওটা ভরা। অন্য একটা নিন।', ta: 'அது நிரம்பிவிட்டது. வேறு ஒன்று.', te: 'అది నిండిపోయింది. ఇంకోటి ఎంచుకోండి.', es: 'Esa está ocupada. Elige otra.', fr: 'Cette case est prise. Choisis-en une autre.', de: 'Das Feld ist belegt. Nimm ein anderes.' };
  function reply() {   // the assistant's move, and what to say about it
    var i = Game.choose(board, now.level); board[i] = 'O';
    return Game.over(board) ? finish() : mine(MINE).replace('{n}', i + 1);
  }
  function finish() { var e = Game.over(board); if (e === 'X') wins[0]++; if (e === 'O') wins[1]++; return mine(END[e]); }
  var closing;
  function told(r) {   // what a game of games.js says came of it
    var g = Games[now.game]; clearTimeout(closing);
    if (r.end === 'X') wins[0]++; if (r.end === 'O') wins[1]++;
    var all = r.say.map(function (s) { return mine(s[0]).replace(/\{(\w)\}/g, function (_, k) { var v = s[1][k]; return typeof v === 'object' ? mine(v) : v; }); });
    if (r.end && !r.done) all.push(mine(END[r.end]));
    all = all.join(' ');
    if (g.close && g.shown.length && !g.end) closing = setTimeout(function () { if (now && Games[now.game] === g) { verdict = told(g.close()); draw(); } }, 5000 + 70 * all.length);   // long enough to hear which cards they were
    return all.charAt(0).toUpperCase() + all.slice(1);
  }
  function put(i) {
    unread = false;
    if (now.game !== 'xo') { verdict = told(Games[now.game].put(i)); draw(); return verdict; }
    if (board[i]) return mine(TAKEN);
    board[i] = 'X'; verdict = Game.over(board) ? finish() : reply(); draw(); return verdict;
  }
  function deal() {   // another round; the other one starts
    unread = false; starts = starts === 'X' ? 'O' : 'X';
    if (now.game !== 'xo') { verdict = told(Games[now.game].deal(now.level, starts)); draw(); return verdict; }
    board = Array(9).fill('');
    verdict = starts === 'O' ? reply() : mine(MOVE); draw(); return verdict;
  }

  // ---- the quiz. Its own words, so that it goes on at once and without the AI
  var RIGHT = { en: "That's right!", hi: 'बिल्कुल सही!', gu: 'બિલકુલ સાચું!', mr: 'अगदी बरोबर!', bn: 'একদম ঠিক!', ta: 'சரியான பதில்!', te: 'సరైన సమాధానం!', es: '¡Correcto!', fr: 'Bonne réponse !', de: 'Richtig!' };
  var WRONG = { en: 'Not quite. It was: ', hi: 'नहीं, सही जवाब है: ', gu: 'ના, સાચો જવાબ છે: ', mr: 'नाही, बरोबर उत्तर आहे: ', bn: 'না, সঠিক উত্তর: ', ta: 'இல்லை, சரியான பதில்: ', te: 'కాదు, సరైన సమాధానం: ', es: 'No, era: ', fr: 'Non, c’était : ', de: 'Nicht ganz. Richtig ist: ' };
  var SCORE = { en: 'You got {n} out of {m}.', hi: 'आपके {m} में से {n} सही हुए।', gu: 'તમારા {m} માંથી {n} સાચા પડ્યા.', mr: 'तुमची {m} पैकी {n} उत्तरं बरोबर आली.', bn: '{m}টির মধ্যে {n}টি ঠিক হয়েছে।', ta: '{m} கேள்விகளில் {n} சரி.', te: '{m} లో {n} సరైనవి.', es: 'Has acertado {n} de {m}.', fr: 'Tu as {n} bonnes réponses sur {m}.', de: '{n} von {m} richtig.' };
  function mine(words) { return words[lang.slice(0, 2)] || words.en; }
  function question() { var q = now.asks[at]; return q ? q.ask + ' ' + q.options.join(', ') + '?' : mine(SCORE).replace('{n}', good).replace('{m}', now.asks.length); }
  function mark(right) {   // what comes after an answer, to be read out
    var q = now && now.kind === 'quiz' && now.asks[at]; if (!q) return '';
    if (right) good++;
    verdict = right ? mine(RIGHT) : mine(WRONG) + q.options[q.right] + '.';
    at++; unread = false; draw(); return question();
  }
  function pick(i) { var next = mark(i === now.asks[at].right); return verdict + ' ' + next; }
  function bare(text) { return text.toLowerCase().replace(/[.,!?।…:;"“”]/g, ' ').replace(/\s+/g, ' ').trim(); }
  var NTH = ['a|first|the first one|number one|पहला|पहला वाला|પહેલું|पहिला', 'b|second|the second one|number two|दूसरा|दूसरा वाला|બીજું|दुसरा', 'c|third|the third one|number three|तीसरा|तीसरा वाला|ત્રીજું|तिसरा', 'd|fourth|the fourth one|number four|चौथा|ચોથું'];
  function chosen(text) {   // which option these words are, or -1: then it is something for the AI
    var q = now.asks[at], said = bare(text).replace(/^(?:option|answer|i think|i think it's|it's|it is|is it) /, '');
    var n = NTH.findIndex(function (x) { return x.split('|').indexOf(said) >= 0; });
    var same = q.options.map(bare).indexOf(said); if (same >= 0) return same;
    if (n >= 0 && n < q.options.length) return n;
    var inside = q.options.map(function (o, i) { return (' ' + said + ' ').indexOf(' ' + bare(o) + ' ') >= 0 ? i : -1; }).filter(function (i) { return i >= 0; });
    return inside.length === 1 && said.split(' ').length < bare(q.options[inside[0]]).split(' ').length + 5 && !/(^|\s)(not|isn't|नहीं|નથી|नाही)(\s|$)/.test(said) ? inside[0] : -1;
  }
  function draw() {
    box.replaceChildren(); box.className = 'screen ' + now.kind;
    DRAW[now.kind](now);
    var x = button('', 'sc-close', hide); x.setAttribute('aria-label', 'Close'); x.append(icon('M6 6l12 12M18 6 6 18')); box.append(x);
    box.hidden = false; body.dataset.screen = now.kind; box.scrollTop = 0;
  }
  function move(by) { unread = false; at = Math.max(0, Math.min(now.steps.length - 1, at + by)); draw(); }
  function show(s, language) {
    if (!s || !DRAW[s.kind]) return;
    var same = now && now.kind === s.kind && now.title === s.title;   // it is still being written
    if (fresh && s.kind !== 'steps') same = false;   // asked for again, so it starts again. Only a recipe keeps their place
    fresh = false;
    if (!same && s.kind === 'game') { board = Array(9).fill(''); starts = 'X'; wins = [0, 0]; }
    if (!same) { at = good = 0; verdict = ''; unread = true; wants = false; }
    now = s; lang = language || 'en';
    if (!same && s.kind === 'game' && s.game !== 'xo') verdict = told(Games[s.game].deal(s.level, starts));
    draw();
  }
  function hide() { if (now && now.kind === 'player') { Player.drop(); wants = false; if (on.play) on.play('closed'); } now = null; at = 0; unread = false; box.hidden = true; box.replaceChildren(); delete body.dataset.screen; }

  // "Next", in the languages we talk in. The whole sentence must be that, or it is something for the AI.
  var GO = [
    [1, 'next|next step|next one|ok next|okay next|go to the next step|done next|आगे|अगला|अगला स्टेप|आगे बताओ|आगे बढ़ो|આગળ|આગલું|આગળ વધો|આગળ કહો|હવે પછી|पुढे|पुढचं|पुढची पायरी|পরের ধাপ|পরেরটা|এরপর|அடுத்து|அடுத்தது|తర్వాత|తర్వాతది|siguiente|el siguiente|suivant|étape suivante|la suite|weiter|nächster schritt'],
    [-1, 'back|go back|previous|previous step|the step before|पीछे|पिछला|पिछला स्टेप|પાછળ|પાછલું|मागे|मागची पायरी|আগেরটা|আগের ধাপ|முந்தையது|వెనక్కి|ముందుది|atrás|el anterior|précédent|étape précédente|zurück|schritt zurück'],
    [0, 'again|repeat|repeat that|say that again|say it again|once more|फिर से|दोबारा|फिर से बोलो|ફરીથી|ફરી કહો|पुन्हा|पुन्हा सांग|আবার|আবার বলুন|மீண்டும்|మళ్ళీ|మళ్లీ చెప్పు|otra vez|repite|encore|répète|noch mal|nochmal|wiederholen']
  ].map(words);
  function words(g) { return [g[0], new Set(g[1].split('|'))]; }
  var DO = [
    ['pause', 'pause|pause it|pause the song|pause the video|wait|रुको|रोको|पॉज़|થોભો|રોકો|थांब|थांबा|থামো|থামুন|நிறுத்து|ఆపు|pausa|attends|pause machen|warte'],
    ['stop', 'stop|stop it|stop the music|stop the song|stop playing|stop the video|close it|turn it off|बंद करो|गाना बंद करो|बंद कर दो|બંધ કરો|ગીત બંધ કરો|बंद करा|বন্ধ করো|বন্ধ করুন|மூடு|ఆపేయి|para|arrête|stopp|ausmachen'],
    ['play', 'play|play it|continue|go on|keep playing|resume|carry on|चलाओ|फिर चलाओ|चालू करो|बजाओ|ચાલુ કરો|વગાડો|चालू करा|চালাও|চালান|தொடரு|కొనసాగించు|sigue|continúa|continue la musique|weiter spielen|spiel weiter']
  ].map(words);
  function hear(text) {   // what to read out now; {play: …} when it was for the player; null when it is something for the AI
    unread = false;
    if (!now) return null;
    var said = bare(text).replace(/\bplease\b/, '').replace(/\s+/g, ' ').trim();
    if (now.kind === 'quiz') { var i = now.asks[at] ? chosen(text) : -1; return i < 0 ? null : pick(i); }
    if (now.kind === 'game') {
      var g = now.game !== 'xo' && Games[now.game], end = g ? g.end && !g.free : Game.over(board), sq = g ? g.read(text) : Game.square(text), more = GO[2][1].has(said) || /^(play again|another round|new game|another one|फिर से खेलो|ફરીથી રમીએ)$/.test(said);
      if (g && g.luck && (sq >= 0 || GO[2][1].has(said))) return g.end ? deal() : put(0);   // "again" rolls again, and after the end either starts a new round
      if (g && g.close && !g.end && GO[2][1].has(said)) return verdict;   // "again" in the middle of a round: say it again
      return more ? deal() : sq >= 0 && !end ? put(sq) : null;
    }
    if (now.kind === 'player' && now.items.length) {
      var d = DO.find(function (x) { return x[1].has(said); }), n = GO.find(function (x) { return x[1].has(said); });
      if (d && d[0] === 'stop') { hide(); return { play: 'closed' }; }
      if (d && d[0] === 'pause') { pause(); return { play: 'paused' }; }
      if (d) { play(); return { play: 'wanted' }; }
      if (!n || (n[0] === 1 && at === now.items.length - 1)) return null;
      go(n[0]); return { play: 'wanted' };
    }
    if (now.kind !== 'steps') return null;
    var g = GO.find(function (x) { return x[1].has(said); });
    if (!g || (g[0] === 1 && at === now.steps.length - 1)) return null;   // after the last one the AI may finish it nicely
    move(g[0]); return now.steps[at];
  }
  function about() {
    if (!now) return '';
    if (now.kind === 'open') return 'A button that opens ' + now.app + ', for ' + now.title + '. Nothing is ordered.';
    if (now.kind === 'food') return 'Food they can order: ' + now.items.map(function (d) { return 'number ' + d.number + ' ' + d.name; }).join(', ') + '.';
    if (now.kind === 'mail') return 'A card with their mail. You can\'t see what is on it.';   // goes to the model
    if (now.kind === 'weather') return 'The weather in ' + now.title + '.';
    if (now.kind === 'news') return 'News about ' + now.title + ': ' + now.items.map(function (n, i) { return (i + 1) + '. ' + n.title; }).join(' ');
    if (now.kind === 'compare') return 'A comparison, ' + now.title + ': ' + now.names.join(', ') + '. ' + now.rows.map(function (r) { return r.join(' | '); }).join('; ');
    if (now.kind === 'steps') return 'Steps, ' + now.title + '. They are at step ' + (at + 1) + ' of ' + now.steps.length + ': ' + now.steps[at];
    if (now.kind === 'quiz') { var q = now.asks[at]; return 'A quiz, ' + now.title + '. ' + good + ' right so far. ' + (q ? 'They are at question ' + (at + 1) + ' of ' + now.asks.length + ': ' + q.ask + ' Right answer: ' + q.options[q.right] + '.' : 'It is finished, all ' + now.asks.length + ' questions.'); }
    if (now.kind === 'game' && now.game !== 'xo') return 'A game on their screen. ' + Games[now.game].about() + ' Only the app can place a move: if they seem to make one, it was not understood, so ask them to say just that one word or number, or tap it. Rounds won: they ' + wins[0] + ', you ' + wins[1] + '.';
    if (now.kind === 'game') return 'A game of X and O. They are X, you are O. Board, squares 1 to 9: ' + board.map(function (x, i) { return x || i + 1; }).join(' ') + '. ' + ({ X: 'They won.', O: 'You won.', '=': 'A draw.' }[Game.over(board)] || 'It is their move. Only the app can place it: if they seem to name a square, it was not understood, so ask for its number and never act as if they had moved.') + ' Rounds won: they ' + wins[0] + ', you ' + wins[1] + '.';
    if (now.kind === 'practice') return 'Phrases to practise, ' + now.title + ': ' + now.phrases.map(function (p) { return p.join(' = '); }).join('; ');
    if (now.kind === 'player') return now.items.length ? 'A video, paused while they talk: ' + now.items[at].title : 'A button that opens YouTube for ' + now.title + '.';
    if (now.kind === 'shares') return 'The share price of ' + now.title + ': ' + now.price + ' ' + now.currency + ' on ' + now.day + '.';
    if (now.kind === 'trains') return 'Direct trains, ' + now.title + (now.day ? ' on ' + now.day : '') + ': ' + now.items.slice(0, 8).map(function (t) { return t.number + ' ' + t.leaves + '-' + t.arrives; }).join(', ');
    if (now.kind === 'train') return 'The stops of train ' + now.title + '.';
    if (now.kind === 'movies') return 'Films, ' + now.title + ': ' + now.items.map(function (m) { return m.title + ' ' + m.year; }).join('; ');
    if (now.kind === 'scores') return 'Cricket: ' + now.items.map(function (m) { return m.title + ': ' + m.status; }).join('; ');
    return 'The story ' + now.title + '.';
  }
  window.Screens = { show: show, hide: hide, hear: hear, about: about, start: function (what) { on = what; }, kind: function () { return now && now.kind; },
    play: play, pause: pause, mark: mark, turn: function () { fresh = true; unread = false; },
    first: function () {   // what follows the answer, once: a step or question to read, or something to play
      if (!unread || !now) return null;
      unread = false;
      return now.kind === 'steps' ? now.steps[at] : now.kind === 'quiz' && now.asks.length ? question() : now.kind === 'player' && now.items.length ? { play: 'wanted' } : now.kind === 'game' && now.game !== 'xo' ? verdict : null;
    },
    feel: function (mood) { if (mood) body.dataset.feel = mood; else delete body.dataset.feel; } };
})();
