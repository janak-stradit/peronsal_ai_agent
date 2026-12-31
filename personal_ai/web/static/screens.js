/* What is shown next to an answer (screens.py): weather, news to tap, a comparison, steps, a story's title, and the giant's look.
   Steps are gone through here, by tapping or by saying "next", so that it doesn't take a trip to the AI each time.
   Screens.start({ask, step}) is told what to do when somebody taps; Screens.about() is what the AI is told is on the screen. */
(function () {
  var box = document.getElementById('screen'), body = document.body, now = null, at = 0, on = {}, lang = 'en';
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
    story: function (s) { box.append(el('h2', s.title)); }
  };
  function draw() {
    box.replaceChildren(); box.className = 'screen ' + now.kind;
    DRAW[now.kind](now);
    var x = button('', 'sc-close', hide); x.setAttribute('aria-label', 'Close'); x.append(icon('M6 6l12 12M18 6 6 18')); box.append(x);
    box.hidden = false; body.dataset.screen = now.kind; box.scrollTop = 0;
  }
  function move(by) { at = Math.max(0, Math.min(now.steps.length - 1, at + by)); draw(); }
  function show(s, language) {
    if (!s || !DRAW[s.kind]) return;
    var same = now && now.kind === s.kind && now.title === s.title;   // it is still being written
    if (!same) at = 0;
    now = s; lang = language || 'en'; draw();
  }
  function hide() { now = null; at = 0; box.hidden = true; box.replaceChildren(); delete body.dataset.screen; }

  // "Next", in the languages we talk in. The whole sentence must be that, or it is something for the AI.
  var GO = [
    [1, 'next|next step|next one|ok next|okay next|go to the next step|done next|आगे|अगला|अगला स्टेप|आगे बताओ|आगे बढ़ो|આગળ|આગલું|આગળ વધો|આગળ કહો|હવે પછી|पुढे|पुढचं|पुढची पायरी|পরের ধাপ|পরেরটা|এরপর|அடுத்து|அடுத்தது|తర్వాత|తర్వాతది|siguiente|el siguiente|suivant|étape suivante|la suite|weiter|nächster schritt'],
    [-1, 'back|go back|previous|previous step|the step before|पीछे|पिछला|पिछला स्टेप|પાછળ|પાછલું|मागे|मागची पायरी|আগেরটা|আগের ধাপ|முந்தையது|వెనక్కి|ముందుది|atrás|el anterior|précédent|étape précédente|zurück|schritt zurück'],
    [0, 'again|repeat|repeat that|say that again|say it again|once more|फिर से|दोबारा|फिर से बोलो|ફરીથી|ફરી કહો|पुन्हा|पुन्हा सांग|আবার|আবার বলুন|மீண்டும்|మళ్ళీ|మళ్లీ చెప్పు|otra vez|repite|encore|répète|noch mal|nochmal|wiederholen']
  ].map(function (g) { return [g[0], new Set(g[1].split('|'))]; });
  function hear(text) {   // the step to read out now, or null when this wasn't about the steps
    if (!now || now.kind !== 'steps') return null;
    var said = text.toLowerCase().replace(/[.,!?।…]/g, ' ').replace(/\bplease\b/, '').replace(/\s+/g, ' ').trim(), g = GO.find(function (x) { return x[1].has(said); });
    if (!g || (g[0] === 1 && at === now.steps.length - 1)) return null;   // after the last one the AI may finish it nicely
    move(g[0]); return now.steps[at];
  }
  function about() {
    if (!now) return '';
    if (now.kind === 'weather') return 'The weather in ' + now.title + '.';
    if (now.kind === 'news') return 'News about ' + now.title + ': ' + now.items.map(function (n, i) { return (i + 1) + '. ' + n.title; }).join(' ');
    if (now.kind === 'compare') return 'A comparison, ' + now.title + ': ' + now.names.join(', ') + '. ' + now.rows.map(function (r) { return r.join(' | '); }).join('; ');
    if (now.kind === 'steps') return 'Steps, ' + now.title + '. They are at step ' + (at + 1) + ' of ' + now.steps.length + ': ' + now.steps[at];
    return 'The story ' + now.title + '.';
  }
  window.Screens = { show: show, hide: hide, hear: hear, about: about, start: function (what) { on = what; }, kind: function () { return now && now.kind; },
    first: function () { return now && now.kind === 'steps' && at === 0 ? now.steps[0] : null; },
    feel: function (mood) { if (mood) body.dataset.feel = mood; else delete body.dataset.feel; } };
})();
