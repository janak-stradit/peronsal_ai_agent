/* The spoken conversation: listen, send the words, say the answer, listen again.
   Listening is the browser's own; speaking is in voice.js. Where it can't listen, the same conversation works by typing. */
(function () {
  var $ = function (id) { return document.getElementById(id); }, body = document.body;
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  var state = 'ready', typing = false, talking = false, muted = false;
  var history = [], pending = null, undo = null, jobs = [], waiting = [];
  var history_ = window.history;   // `history` is the conversation here
  var turn = 0, rec = null, quiet = 0, live = null, request = null;
  // Only the person's voice, when they taught it (see my-voice.js). Otherwise listening works as it always did.
  var picky = body.hasAttribute('data-only-me') && window.Ears && Ears.can, ears = false, ownTrack = true, ignored = 0, check = 0, calls = 0, excuse = '';
  // The language we talk in, remembered on this device. English is in the person's own accent when the browser is set to one.
  var KEY = 'talk-language', code = 'en', lang = 'en-US';
  var HELLO = { hi: 'नमस्ते {n}! बताइए, क्या काम है?', gu: 'નમસ્તે {n}! કહો, શું કામ છે?', mr: 'नमस्कार {n}! बोला, काय काम आहे?', bn: 'নমস্কার {n}! বলুন, কী দরকার?',
    ta: 'வணக்கம் {n}! சொல்லுங்கள், என்ன வேண்டும்?', te: 'నమస్తే {n}! చెప్పండి, ఏం కావాలి?', es: '¡Hola, {n}! ¿Qué necesitas?', fr: 'Bonjour {n} ! Que puis-je faire pour toi ?', de: 'Hallo {n}! Was kann ich für dich tun?' };
  var LATER = { hi: 'अभी नहीं', gu: 'હમણાં નહીં', mr: 'आत्ता नको', bn: 'এখন না', ta: 'இப்போது வேண்டாம்', te: 'ఇప్పుడు వద్దు', es: 'Ahora no', fr: 'Pas maintenant', de: 'Jetzt nicht' };
  function tag(c) { var o = $('lang').querySelector('option[value="' + c + '"]'); return o ? o.dataset.tag : 'en-US'; }
  function speakIn(c) {
    if (!$('lang').querySelector('option[value="' + c + '"]')) c = 'en';
    code = $('lang').value = c; lang = c === 'en' && /^en\b/i.test(navigator.language || '') ? navigator.language : tag(c); $('log').lang = c;
  }

  var WORDS = {
    ready: ['Hi ' + body.dataset.name, 'Ask me anything, or tell me what to set up.'],
    listening: ["I'm listening", "Pause when you're done."],
    thinking: ['One moment', "I'm thinking about it."],
    speaking: ['', 'Tap me to interrupt.'],
    muted: ["You're muted", "I can't hear you until you unmute."],
    paused: ['Still there?', 'Tap the button when you want to go on.'],
    blocked: ["I can't hear you yet", 'The microphone is off for this app.'],
    typing: ['Type to me', 'Ask me anything, or tell me what to set up.']
  };

  function set(next, title, hint) {
    state = next; body.dataset.state = next;
    if (next === 'speaking') title = title || (pending ? 'Shall I?' : 'Here you go');
    $('status').textContent = title || WORDS[next][0];
    $('hint').textContent = hint || (next === 'listening' && pending && pending.ready ? 'Say yes or no, or tell me what to change.' : WORDS[next][1]);
    $('bird').disabled = next !== 'speaking';
    var inCall = talking && !typing;
    $('before').hidden = inCall || typing; $('call').hidden = !inCall; $('type').hidden = !typing;
    $('start').lastElementChild.textContent = next === 'blocked' ? 'Try the microphone again' : next === 'paused' ? 'Keep talking' : 'Start talking';
    $('privacy').hidden = next !== 'ready';
  }

  // ---------------------------------------------------------------- what is on screen
  function el(tag, text, cls) { var e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; }
  function add(node) { $('log').append(node); $('log').scrollTop = $('log').scrollHeight; return node; }
  function heard(text, done) {
    if (!live) live = add(el('p', '', 'you live'));
    live.textContent = text; $('log').scrollTop = $('log').scrollHeight;
    if (done) { live.classList.remove('live'); live = null; }
  }
  function forget() { if (live) { live.remove(); live = null; } }
  function icon(path) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS(s.namespaceURI, 'path');
    s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true'); p.setAttribute('d', path); s.append(p); return s;
  }
  function button(label, cls, act) { var b = el('button', label, cls); b.type = 'button'; b.addEventListener('click', act); return b; }

  function showCard(card) {
    var box = el('div', '', 'ask-card'), row = el('div');
    row.append(button(card.yes, 'btn-main', function () { said('Yes', card.yes); }), button(LATER[code] || 'Not now', 'btn-line', function () { said('No', LATER[code] || 'Not now'); }));
    box.append(el('b', card.title), el('span', card.detail), row);
    $('card').replaceChildren(box);
  }
  function showDone(done) {
    var box = el('div', '', 'done-card'), words = el('span');
    words.append(el('b', done.title), done.detail || '');
    box.append(icon('m5 12 5 5 9-10'), words);
    if (done.undo) box.append(button('Undo', 'text-btn', function () { said('undo', 'Undo'); }));
    $('card').replaceChildren(box);
  }
  function showSources(list) {
    var box = el('div', '', 'found'), all = el('ul');
    list.forEach(function (s) {
      if (!/^https?:\/\//.test(s.url)) return;
      var a = el('a', s.title), li = el('li'); a.href = s.url; a.target = '_blank'; a.rel = 'noopener noreferrer';
      li.append(a, el('span', s.site)); all.append(li);
    });
    box.append(el('b', 'Where I looked'), all); add(box);
  }
  function helpWithMic() {
    var box = el('div', '', 'ask-card');
    box.append(el('b', 'Turn on the microphone'), el('span', 'In a browser, press the icon next to the address and allow the microphone. In the installed app, open your device settings, find this app and allow the microphone. Then try again.'));
    $('card').replaceChildren(box);
  }

  // ---------------------------------------------------------------- listening
  function hush() { check++; if (ears) Ears.rest(); if (rec) { var r = rec; rec = null; r.onend = r.onresult = r.onerror = null; try { r.abort(); } catch (e) {} } forget(); }

  function listen() {
    if (!talking || typing) return;
    if (muted) { set('muted'); return; }
    if (waiting.length) { say(waiting.shift(), false, 'en'); return; }
    hush();
    var r = rec = new Recognition(), words = '', problem = '', sure = 0;
    r.lang = lang; r.interimResults = true; r.continuous = false; r.maxAlternatives = 1;
    r.onresult = function (e) {
      words = Array.from(e.results).map(function (x) { return x[0].transcript; }).join(' ').replace(/\s+/g, ' ').trim();
      sure = Math.max.apply(null, Array.from(e.results).map(function (x) { return x.isFinal ? x[0].confidence || 0 : 0; }));
      if (words) { quiet = 0; heard(words); }
    };
    r.onerror = function (e) { problem = e.error; };
    r.onend = function () {
      if (rec !== r) return;
      rec = null;
      if (words && sure > 0 && sure < 0.4) { miss("I didn't catch that. Please say it again."); return; }  // mostly noise
      if (words) { if (ears) judge(words); else said(words); return; }
      if (ears && ownTrack && problem && problem !== 'no-speech' && problem !== 'aborted' && problem !== 'network') { ownTrack = false; listen(); return; }
      if (problem === 'not-allowed' || problem === 'service-not-allowed') { stop('blocked'); helpWithMic(); return; }
      if (problem === 'audio-capture') { stop('blocked', 'I can\'t find a microphone', 'Connect one, or type to me instead.'); return; }
      if (problem === 'network' || problem === 'language-not-supported') { type(true, 'Listening isn\'t available right now, so please type to me.'); return; }
      if (++quiet > 3) { stop('paused'); return; }   // nobody is talking: don't keep the microphone open
      setTimeout(function () { if (state === 'listening' && !rec) listen(); }, 250);
    };
    set('listening', '', excuse); excuse = '';
    if (ears) Ears.begin();
    try {
      // Chrome and Edge can listen to the cleaned sound itself; where that isn't possible they use the microphone directly.
      if (ears && ownTrack && Ears.track()) { try { r.start(Ears.track()); return; } catch (e) { ownTrack = false; } }
      r.start();
    } catch (e) { rec = null; stop('paused'); }
  }

  function miss(why) {  // something that wasn't for me: say so and go on, but not for ever
    forget();
    if (++ignored > 12) { ignored = 0; stop('paused', "It's noisy around you", 'I kept hearing other sounds. Tap the button when you want to go on.'); return; }
    excuse = why; listen();
  }

  // Were those words the person's? Anything that wasn't is dropped, and never sent on.
  function judge(words) {
    var mine = ++check;
    Ears.who().then(function (who) {
      if (mine !== check || state !== 'listening') return;
      if (who === 'me' || who === 'unknown') {
        if (who === 'unknown') { $('note').textContent = "I couldn't check whose voice that was, so I listened to it."; }
        said(words, '', who === 'unknown'); return;
      }
      miss(who === 'other' ? 'I heard someone else and ignored it. Go ahead.'
        : who === 'both' ? 'Someone else was talking too. Please say that again.'
        : pending ? "That was too short to know it was you. Say a few more words, or use the buttons." : 'That was too short to know it was you. Say a few more words.');
    });
  }

  // ---------------------------------------------------------------- speaking
  function silence() { Voice.stop(); }

  function say(text, aside, spoken) {  // spoken: the language of this answer, when it isn't the chosen one
    var c = spoken || code; add(el('p', text)).lang = c;
    if (!aside) history.push({ role: 'assistant', text: text });  // private answers are never sent on to the model
    if (typing || !talking) { set(typing ? 'typing' : 'ready'); return; }
    hush(); set('speaking');
    if (c !== 'en' && !Voice.has(tag(c))) {   // the words are on the screen, but nothing here can say them
      $('note').textContent = "This browser has no " + $('lang').selectedOptions[0].textContent + " voice, so please read my answers. Microsoft Edge has voices for more languages."; $('note').hidden = false;
      setTimeout(function () { if (state === 'speaking') listen(); }, 1500 + text.length * 60); return;
    }
    Voice.speak(text, listen, tag(c));
  }

  // ---------------------------------------------------------------- one turn
  function said(text, shown, keepNote) {
    if (state === 'thinking') return;
    hush(); silence(); heard(shown || text, true); quiet = ignored = 0;
    if (keepNote) $('note').hidden = false;
    var mine = ++turn, before = history.slice(-12), form = new FormData(), asked = pending;
    history.push({ role: 'user', text: text });
    form.append('csrf', $('csrf').value); form.append('text', text); form.append('lang', code); form.append('history', JSON.stringify(before));
    form.append('pending', JSON.stringify(pending && pending.action)); form.append('undo', JSON.stringify(undo));
    pending = undo = null;  // each yes is used once, even if the call ends before the answer comes back
    set('thinking');
    request = new AbortController();
    var timer = setTimeout(function () { request.abort(); }, 75000);
    fetch('/api/talk', { method: 'POST', body: form, signal: request.signal }).then(function (r) {
      if (r.redirected) { location.href = '/login'; throw 0; }
      if (!/json/.test(r.headers.get('content-type') || '')) throw new Error('This page is out of date. Please reload it.');
      return r.json().then(function (d) { return r.ok ? d : { say: d.detail || 'Something went wrong. Please try again.', keep: true }; });
    }).catch(function (e) {
      if (e === 0) return null;
      // The words may have reached the server, so a change is never sent twice by itself.
      return { say: e instanceof TypeError || e.name === 'AbortError' ? 'I lost the connection. Check your routines before asking again.' : e.message };
    }).then(function (d) {
      clearTimeout(timer);
      if (!d || mine !== turn) return;
      undo = d.done && d.done.undo || null;
      if (d.keep) pending = asked;
      else { pending = d.pending ? { action: d.pending, ready: !!d.card } : null; $('card').replaceChildren(); }
      if (d.card) showCard(d.card);
      if (d.done) showDone(d.done);
      if (d.note) { $('note').textContent = d.note; $('note').hidden = false; } else if (!keepNote) $('note').hidden = true;
      (d.runs || []).forEach(follow);
      say(d.say, d.private, d.lang);
      if (d.sources && d.sources.length) showSources(d.sources);
      $('log').scrollTop = $('log').scrollHeight;   // the card may have made it smaller
      if (typing) $('words').focus();
    });
  }

  // Work it started: show it, and tell the person when it is ready.
  function follow(run) {
    var row = el('div', '', 'job'), words = el('span', 'Getting ' + run.title + '…');
    row.append(icon('M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0'), words);
    jobs.push({ id: run.id, title: run.title, row: row, words: words, since: Date.now() });
    setTimeout(function () { add(row); }, 0);
  }
  setInterval(function () {
    jobs.forEach(function (j) {
      if (j.busy) return;
      if (Date.now() - j.since > 300000) { jobs.splice(jobs.indexOf(j), 1); j.words.textContent = j.title + ' is taking long. It will appear on your Today page.'; return; }
      j.busy = true;
      fetch('/api/talk/runs/' + j.id).then(function (r) {
        if (r.status === 404) { j.gone = true; return {}; }
        return r.ok && !r.redirected ? r.json() : { status: 'running' };
      }).then(function (d) {
        j.busy = false;
        if (j.gone) { jobs.splice(jobs.indexOf(j), 1); j.row.remove(); return; }
        if (d.status === 'running') return;
        jobs.splice(jobs.indexOf(j), 1);
        j.row.replaceChildren(icon(d.status === 'ready' ? 'm5 12 5 5 9-10' : 'M12 8v5M12 16.5v.1'), el('span', j.title + (d.status === 'ready' ? ' is ready' : " didn't work this time")));
        // Never talk over the person: wait for a gap.
        if (typing || (state === 'listening' && !live)) say(d.say, false, 'en'); else waiting.push(d.say);
      }).catch(function () { j.busy = false; });
    });
  }, 2500);

  // ---------------------------------------------------------------- buttons
  function stop(next, title, hint) {
    talking = false; muted = false; quiet = 0; hush(); silence(); excuse = ''; calls++;
    if (picky) { ears = false; Ears.close(); }  // also when it was still being switched on
    $('mute').setAttribute('aria-pressed', 'false'); $('mute').lastElementChild.textContent = 'Mute';
    set(next || 'ready', title, hint);
  }
  function start() {
    if (!Recognition) { type(true, "This browser can't listen, so please type to me. Chrome, Edge and Safari can."); return; }
    talking = true; typing = false; quiet = 0;
    if (state === 'blocked') $('card').replaceChildren();
    var ready = Voice.unlock();   // on the tap itself: phones require that
    var call = ++calls;
    if (picky) {
      set('thinking', 'One moment', "I'm turning on the microphone.");
      ready = Promise.all([Ears.open(), ready]).then(function () { if (call === calls) { ears = true; Ears.rest(); } }, function (e) {
        if (call !== calls) return;
        if (e && e.name === 'NotAllowedError') { stop('blocked'); helpWithMic(); return; }
        $('note').textContent = "I can't check whose voice it is right now, so I may hear other people too."; $('note').hidden = false;
      });
    }
    ready.then(function () { if (call !== calls || !talking) return; if (history.length) { silence(); listen(); } else say(HELLO[code] ? HELLO[code].replace('{n}', body.dataset.name) : 'Hey ' + body.dataset.name + "! What's on your mind?"); });
  }
  function type(on, why) {
    stop('ready'); typing = on;
    $('mode').textContent = on ? 'Talk instead' : 'Type instead';
    set(on ? 'typing' : 'ready', '', why);
    while (on && waiting.length) say(waiting.shift(), false, 'en');
    if (on) $('words').focus();
  }
  $('lang').addEventListener('change', function () {
    speakIn($('lang').value);
    try { localStorage.setItem(KEY, code); } catch (e) {}
    if (state === 'listening') listen();
  });
  (function () {
    var saved = ''; try { saved = localStorage.getItem(KEY); } catch (e) {}
    speakIn(saved || (navigator.language || 'en').slice(0, 2).toLowerCase());
  })();
  (function () {  // from the Skills page: the start of a request, for the person to finish and send
    var ask = new URLSearchParams(location.search).get('ask');
    if (!ask) return;
    history_.replaceState(null, '', '/talk'); type(true); $('words').value = ask.slice(0, 300); $('words').focus();
  })();
  $('start').addEventListener('click', start);
  $('end').addEventListener('click', function () { stop('ready', 'Talk to you soon', 'Everything you agreed to is on your Routines page.'); $('start').focus(); });
  $('bird').addEventListener('click', function () { if (state === 'speaking') { silence(); listen(); } });
  $('mode').addEventListener('click', function () { if (typing) { type(false); start(); } else type(true); });
  $('mute').addEventListener('click', function () {
    muted = !muted;
    $('mute').setAttribute('aria-pressed', String(muted)); $('mute').lastElementChild.textContent = muted ? 'Unmute' : 'Mute';
    if (muted && state === 'listening') { hush(); set('muted'); } else if (!muted && state === 'muted') listen();
  });
  $('type').addEventListener('submit', function (e) {
    e.preventDefault();
    var text = $('words').value.trim();
    if (text && state !== 'thinking') { $('words').value = ''; said(text); }
  });
  // Leaving the page or the app switches the microphone off.
  document.addEventListener('visibilitychange', function () { if (document.hidden && talking) stop('paused'); });
  window.addEventListener('pagehide', function () { stop('ready'); });
})();
