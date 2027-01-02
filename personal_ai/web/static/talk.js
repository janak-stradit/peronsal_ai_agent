/* The spoken conversation: listen, send the words, say the answer while it is still being written, listen again.
   In English the server listens and the microphone stays on, so the person can interrupt (live.js); otherwise listening is
   the browser's own. Speaking is in voice.js. Where it can't listen, the same conversation works by typing. */
(function () {
  var $ = function (id) { return document.getElementById(id); }, body = document.body;
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  var state = 'ready', typing = false, talking = false, muted = false;
  var history = [], pending = null, undo = null, jobs = [], waiting = [];
  var history_ = window.history;   // `history` is the conversation here
  var talkId = newId(), sent = 0, over = 0;   // for past talks. over: the turn that the next one replaces
  var judging = '', ended = false;   // judging: words whose voice is being checked. ended: they pressed End
  var turn = 0, rec = null, quiet = 0, live = null, request = null;
  // Only the person's voice, when they taught it (see my-voice.js). Otherwise listening works as it always did.
  var picky = body.hasAttribute('data-only-me') && window.Ears && Ears.can, ears = false, ownTrack = true, ignored = 0, check = 0, calls = 0, excuse = '', trust = false;   // trust: they told us it was them, so stop checking
  // Live listening. near: it is on in this call. queued: words that came while an answer was being worked on.
  var near = false, queued = '', saying = null, idle = null;
  // The language we talk in, remembered on this device. English is in the person's own accent when the browser is set to one.
  var KEY = 'talk-language', code = 'en', lang = 'en-US';
  var HELLO = { hi: 'नमस्ते {n}! बताइए, क्या काम है?', gu: 'નમસ્તે {n}! કહો, શું કામ છે?', mr: 'नमस्कार {n}! बोला, काय काम आहे?', bn: 'নমস্কার {n}! বলুন, কী দরকার?',
    ta: 'வணக்கம் {n}! சொல்லுங்கள், என்ன வேண்டும்?', te: 'నమస్తే {n}! చెప్పండి, ఏం కావాలి?', es: '¡Hola, {n}! ¿Qué necesitas?', fr: 'Bonjour {n} ! Que puis-je faire pour toi ?', de: 'Hallo {n}! Was kann ich für dich tun?' };
  var LATER = { hi: 'अभी नहीं', gu: 'હમણાં નહીં', mr: 'आत्ता नको', bn: 'এখন না', ta: 'இப்போது வேண்டாம்', te: 'ఇప్పుడు వద్దు', es: 'Ahora no', fr: 'Pas maintenant', de: 'Jetzt nicht' };
  function newId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    var b = crypto.getRandomValues(new Uint8Array(16)); b[6] = b[6] & 15 | 64; b[8] = b[8] & 63 | 128;
    return Array.from(b, function (x) { return (x + 256).toString(16).slice(1); }).join('').replace(/^(.{8})(.{4})(.{4})(.{4})/, '$1-$2-$3-$4-');
  }
  function tag(c) { var o = $('lang').querySelector('option[value="' + c + '"]'); return o ? o.dataset.tag : 'en-US'; }
  function speakIn(c) {
    if (!$('lang').querySelector('option[value="' + c + '"]')) c = 'en';
    code = $('lang').value = c; $('tongue').querySelector('b').textContent = $('lang').selectedOptions[0].textContent; lang = c === 'en' && /^en\b/i.test(navigator.language || '') ? navigator.language : tag(c); $('log').lang = c;
  }

  var WORDS = {
    ready: ['Hi ' + body.dataset.name + ', what shall we do?', 'Ask me anything, or tell me what to set up.'],
    listening: ["I'm listening", "Take your time. Press I'm done to send it at once."],
    thinking: ['One moment', "I'm thinking about it."],
    speaking: ['', 'Tap me to interrupt.'],
    playing: ['Playing', "I'm not listening now. Tap the button to pause and talk."],
    muted: ["You're muted", "I can't hear you until you unmute."],
    paused: ['Still there?', 'Tap the button when you want to go on.'],
    blocked: ["I can't hear you", 'The microphone is off for this app. In a browser, press the icon next to the address and allow it. In the installed app, open your device settings, find this app and allow the microphone.'],
    done: ["Here's what we did", ''],
    typing: ['Type to me', 'Ask me anything, or tell me what to set up.']
  };

  // The big button is always in the same place; what it does follows what is happening.
  var MAIN = { listening: "I'm done", thinking: 'Stop', speaking: 'Let me speak', playing: 'Let me speak', muted: 'Unmute', paused: 'Keep talking', blocked: 'Try again' };

  function set(next, title, hint) {
    state = next; body.dataset.state = next;
    if (next === 'speaking') title = title || (pending ? 'Shall I?' : 'Here you go');
    $('status').textContent = title || WORDS[next][0];
    $('hint').textContent = hint || (next === 'listening' && pending && pending.ready ? 'Say yes or no, or tell me what to change.' : next === 'speaking' && near && Voice.own(tag(code)) ? 'Just talk to interrupt me.' : WORDS[next][1]);
    if (near) hear();
    $('bird').disabled = next !== 'speaking';
    var inCall = talking && !typing, fresh = next === 'ready' && !history.length;
    body.toggleAttribute('data-asking', !!(pending && pending.ready) && /speaking|listening|typing|playing/.test(next));
    $('type').hidden = !typing; $('start').hidden = typing; $('mute').hidden = $('end').hidden = !inCall; $('tongue').hidden = $('past').hidden = inCall;
    $('dock').hidden = next === 'done'; $('after').hidden = $('did').hidden = next !== 'done';
    $('start').lastElementChild.textContent = MAIN[next] || 'Tap and talk';
    $('privacy').hidden = next !== 'ready'; $('ideas').hidden = !fresh;
  }

  // ---------------------------------------------------------------- what is on screen
  function el(tag, text, cls) { var e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; }
  // Keep the newest words in view. An answer too long for the space moves up as it is read.
  var read = 1;
  function keepUp() {
    var open = document.querySelector('.correct'); if (open) { open.scrollIntoView({ block: 'nearest' }); return; }
    var box = $('log'), p = box.lastElementChild, over = p ? p.offsetHeight - box.clientHeight : 0;
    box.scrollTop = state === 'speaking' && over > 0 ? box.scrollHeight - box.clientHeight - over * (1 - read) : box.scrollHeight;
  }
  if (window.ResizeObserver) new ResizeObserver(keepUp).observe($('log'));
  function add(node) { $('log').append(node); keepUp(); return node; }
  function heard(text, done) {
    if (!live) live = add(el('p', '', 'you live'));
    live.textContent = text; keepUp();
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
  // What was done in this conversation, shown when it ends. Undo there is the same as saying it.
  var did = [];
  function wrapUp() {
    $('did').firstElementChild.replaceChildren.apply($('did').firstElementChild, did.map(function (d) {
      var li = el('li'), words = el('span', d.title); words.append(el('small', d.gone ? 'Undone' : d.detail || '')); li.append(words);
      if (d.undo && !d.gone) { var b = button('Undo', '', function () { b.disabled = true; undo = d.undo; said('undo', 'Undo'); }); b.setAttribute('aria-label', 'Undo: ' + d.title); li.append(b); }
      return li;
    }));
    $('card').replaceChildren(); $('note').hidden = true; set('done');
  }

  // ---------------------------------------------------------------- listening
  function hear() {   // the microphone is off only when they muted it, or when our own voice would be heard as theirs
    clearTimeout(idle);
    Live.tell({ on: !muted && !typing && (state === 'listening' || state === 'thinking' || (state === 'speaking' && Voice.own(tag(code)))) });
    if (state === 'listening') idle = setTimeout(function () { stop('paused'); }, 60000);   // nobody is talking: don't keep the microphone open
  }
  var ON = {
    start: function () { clearTimeout(idle); if (state === 'speaking') Voice.duck(true); else if (state === 'listening') $('hint').textContent = 'Go on…'; },
    sure: function () { if (state === 'speaking') interrupt(); },
    writing: function () { if (state === 'listening') $('hint').textContent = 'Writing that down…'; },
    nothing: function (d) {
      Voice.duck(false); if (d.slow) handOver();
      if (state === 'listening') { set('listening', '', d.failed ? "I didn't catch that. Please say it again." : ''); }
    },
    heard: function (d) {
      if (!talking || muted) return;
      if (d.slow) handOver();
      if (!mine(d.who)) {
        Voice.duck(false);
        if (state === 'listening') { set('listening'); missed(d.text, d.who); }
        return;
      }
      if (state === 'thinking') { more(d.text); return; }
      if (state === 'speaking') interrupt();
      said(d.text);
    },
    lost: function () { if (!talking) return; near = false; Live.close(); if (state === 'listening' || state === 'muted') { if (Recognition) listen(); else stop('paused'); } }
  };
  function handOver() {   // this computer is too busy to write down what they say
    if (!near || !Recognition) return;
    near = false; Live.close(); $('note').textContent = 'This computer is busy, so your browser listens for now.'; $('note').hidden = false;
    setTimeout(function () { if (state === 'listening') listen(); }, 0);
  }
  function mine(who) { return trust || who === 'me' || who === 'unknown' || (who === 'unsure' && !pending); }   // a yes needs to be surely theirs
  // Words that were not taken as theirs stay on the screen, with a way to say that they were.
  function missed(text, who) {
    var old = $('log').querySelector('.missed'); if (old) old.remove();
    var box = el('div', '', 'missed');
    box.append(el('span', who === 'other' ? 'This sounded like someone else, so I left it:' : who === 'both' ? 'Someone else was talking too, so I left this:' : who === 'noise' ? "I'm not sure I heard this right:" : "I'm not sure this was you:"), el('b', text),
      button(who === 'noise' ? "Yes, that's right" : 'That was me', 'btn-main', function () {
        if (state === 'thinking') return;
        if (who !== 'noise') {
          trust = true; $('note').textContent = "Thanks. I won't check whose voice it is until you reload this page."; $('note').hidden = false;
          if (who !== 'both') post('/api/talk/mine', {}).then(function (d) { if (d.learned) $('note').textContent = "Thanks. I'm learning your voice, so I'll know it better next time. I won't check it until you reload this page."; });
        }
        box.remove(); if (state === 'speaking') interrupt(); said(text, '', who !== 'noise');
      }));
    add(box);
  }
  // The talk stopped before I could answer, for example because another window came in front.
  function keepWords(text) {
    var old = $('log').querySelector('.missed'); if (old) old.remove();
    var box = el('div', '', 'missed');
    box.append(el('span', 'I stopped listening before I could answer this:'), el('b', text), button('Answer it now', 'btn-main', function () { box.remove(); if (talking) said(text); else start(text); }));
    add(box);
  }
  function post(url, fields) {
    var form = new FormData(); form.append('csrf', $('csrf').value);
    Object.keys(fields).forEach(function (k) { form.append(k, fields[k]); });
    return fetch(url, { method: 'POST', body: form }).then(function (r) { return r.ok && !r.redirected ? r.json() : {}; }).catch(function () { return {}; });
  }
  // What I heard can be put right: the words that were changed are remembered (learning.py), and the question is asked again.
  function correctable(row) {
    $('log').querySelectorAll('.fix').forEach(function (b) { b.remove(); });
    var b = button('', 'fix', function () { correct(row); }); b.setAttribute('aria-label', 'Correct what I heard');
    b.append(icon('M4 20h4L19 9l-4-4L4 16zM13 7l4 4')); row.append(b);
  }
  function correct(row) {
    if (state === 'thinking' || !row.isConnected) return;
    var was = row.firstChild.textContent, form = el('form', '', 'correct'), box = el('input'), wasMuted = muted;
    if (talking) { if (state === 'speaking') interrupt(); hush(); if (!muted) $('mute').click(); }   // I don't listen while they type
    box.value = was; box.maxLength = 2000; box.setAttribute('aria-label', 'What you said');
    form.append(box, el('span', "I'll remember the words you change, so I hear them right next time."), button('Ask again', 'btn-main', function () { form.requestSubmit(); }), button('Cancel', 'btn-line', back));
    function back() { form.replaceWith(row); if (talking && !wasMuted && muted) $('mute').click(); }
    form.addEventListener('submit', function (e) {
      e.preventDefault(); var now = box.value.trim(); if (!now) return;
      form.replaceWith(row); if (muted && !wasMuted) { muted = false; $('mute').setAttribute('aria-pressed', 'false'); $('mute').textContent = 'Mute'; }
      if (now === was) { if (talking) listen(); return; }
      post('/learned/heard', { heard: was, right: now }).then(function (d) {
        said(now, '', (d.learned || []).length);
        if ((d.learned || []).length) { $('note').textContent = 'Learned: ' + d.learned.join('. ') + '.'; $('note').hidden = false; }
      });
    });
    row.replaceWith(form); box.focus(); keepUp();
  }
  // They went on talking after we had started on an answer: take both parts together. A yes that is under way is never cut off.
  function more(text) {
    if (!request || request.fixed) { queued = (queued + ' ' + text).trim(); return; }
    turn++; request.abort(); request = null; over = sent;
    var last = history.pop(), row = $('log').querySelector('.you:last-of-type'); if (row) row.remove();
    state = 'listening'; said(((last && last.text) || '') + ' ' + text);
  }

  function hush() { check++; if (ears) Ears.rest(); if (rec) { var r = rec; rec = null; r.abort(); } forget(); }

  // How long to stay quiet before it is their turn no more, given what they said so far. A last word such as "and" means there is more.
  var phone = /Android|iPhone|iPad|iPod/.test(navigator.userAgent);
  var OPEN = new Set(('and or but so because if when the a an to of for with about at in on my your is are that um uh like ' +
    'और या कि लेकिन मगर क्योंकि तो अगर जो के का की में से को पर मुझे मेरा मेरे मेरी मतलब ' + 'અને કે પણ તો જો માટે ની નો ના ને માં થી પર મને મારે મારો મારી એટલે કારણ ' +
    'आणि किंवा पण कारण जर तर मला माझा माझे म्हणजे ' + 'আর এবং কিন্তু কারণ যদি আমার মানে ' + 'மற்றும் ஆனால் ஏனென்றால் எனக்கு ' + 'మరియు కానీ ఎందుకంటే నాకు ' +
    'y o pero porque si el la los un una de para con que mi en ' + 'et ou mais parce le les un une de pour avec que mon ma dans ' + 'und oder aber weil wenn der die das ein eine zu für mit mein im').split(' '));
  function patience(text) {
    var w = text.toLowerCase().split(' ');
    return OPEN.has(w[w.length - 1].replace(/[.,…]+$/, '')) || /,$/.test(text) ? 4000 : w.length < 5 ? 1800 : 2800;
  }

  function listen() {
    if (!talking || typing) return;
    if (muted) { set('muted'); return; }
    if (waiting.length) { say(waiting.shift(), false, 'en'); return; }
    hush();
    if (queued) { var q = queued; queued = ''; state = 'listening'; said(q); return; }
    if (near) { set('listening', '', excuse); excuse = ''; return; }
    if (!Recognition) { stop('paused'); return; }
    // The browser may stop at a short pause. That isn't the end: it goes on listening, and the parts are put together, until
    // they have been quiet for long enough or press I'm done.
    var parts = '', words = '', problem = '', sure = 0, still = null, over = false, r = rec = { stop: function () {}, abort: function () {} };
    function all() { return (parts + ' ' + words).replace(/\s+/g, ' ').trim(); }
    function wait() { clearTimeout(still); if (all()) still = setTimeout(r.finish, patience(all())); }
    r.finish = function () {
      clearTimeout(still); over = true;
      if (rec !== r) return;
      r.stop();
      still = setTimeout(function () { if (rec === r) { r.abort(); r.over(); } }, 1200);   // some browsers never report the end
    };
    function hearing() {
      var h = new Recognition();
      h.lang = lang; h.interimResults = true; h.continuous = !phone; h.maxAlternatives = 1;
      h.onresult = function (e) {
        if (rec !== r) return;
        words = Array.from(e.results).map(function (x) { return x[0].transcript; }).join(' ');
        sure = Math.max.apply(null, [sure].concat(Array.from(e.results).map(function (x) { return x.isFinal ? x[0].confidence || 0 : 0; })));
        if (all()) { quiet = 0; heard(all()); if (!over) wait(); }
      };
      h.onerror = function (e) { problem = e.error; };
      h.onend = function () {
        if (rec !== r) return;
        var said_ = all();
        if (over || !said_ || (problem && problem !== 'no-speech')) { r.over(); return; }
        parts = said_; words = ''; problem = '';      // only a pause
        try { hearing(); } catch (e) { r.over(); }
      };
      r.stop = function () { try { h.stop(); } catch (e) {} };
      r.abort = function () { h.onend = h.onresult = h.onerror = null; try { h.abort(); } catch (e) {} };
      // Chrome and Edge can listen to the cleaned sound itself; where that isn't possible they use the microphone directly.
      if (ears && ownTrack && Ears.track()) { try { h.start(Ears.track()); return; } catch (e) { ownTrack = false; } }
      h.start();
    }
    r.over = function () {
      clearTimeout(still);
      if (rec !== r) return;
      rec = null; words = all();
      if (words && sure > 0 && sure < 0.4 && words.split(' ').length < 3) { miss(words, 'noise'); return; }  // mostly noise
      if (words) { if (ears && !trust) judge(words); else said(words); return; }
      if (ears && ownTrack && problem && problem !== 'no-speech' && problem !== 'aborted' && problem !== 'network') { ownTrack = false; listen(); return; }
      if (problem === 'not-allowed' || problem === 'service-not-allowed') { stop('blocked'); return; }
      if (problem === 'audio-capture') { stop('blocked', 'I can\'t find a microphone', 'Connect one, or type to me instead.'); return; }
      if (problem === 'network' || problem === 'language-not-supported') { type(true, 'Listening isn\'t available right now, so please type to me.'); return; }
      if (++quiet > 3) { stop('paused'); return; }   // nobody is talking: don't keep the microphone open
      setTimeout(function () { if (state === 'listening' && !rec) listen(); }, 250);
    };
    set('listening', '', excuse); excuse = '';
    if (ears) Ears.begin();
    try { hearing(); } catch (e) { rec = null; stop('paused'); }
  }

  function miss(text, who) {  // something that wasn't for me: say so and go on, but not for ever
    forget();
    if (++ignored > 12) { ignored = 0; stop('paused', "It's noisy around you", 'I kept hearing other sounds. Tap the button when you want to go on.'); return; }
    listen(); missed(text, who);
  }

  // Were those words the person's? Anything that wasn't is dropped, and never sent on.
  function judge(words) {
    var now = ++check, asked = calls; judging = words;
    $('hint').textContent = 'One moment…';
    Ears.who(code).then(function (who) {
      if (judging === words) judging = '';
      if (ended || typing) return;            // they pressed End, or type now
      if (now !== check || state !== 'listening') {   // something else happened meanwhile: what they said is still not lost
        if (!mine(who)) return;
        post('/api/talk/kept', { state: state, same: now === check ? 1 : 0, call: asked === calls ? 1 : 0 });
        if (state === 'listening') said(words); else if (state === 'thinking' || state === 'speaking') queued = (queued + ' ' + words).trim(); else keepWords(words);
        return;
      }
      if (mine(who)) {
        if (who === 'unknown') { $('note').textContent = "I couldn't check whose voice that was, so I listened to it."; }
        said(words, '', who === 'unknown'); return;
      }
      miss(words, who);
    });
  }

  // ---------------------------------------------------------------- speaking
  function silence() { Voice.stop(); if (saying) { saying.end = null; saying = null; } }

  // An answer that is still being written: each sentence is shown and read out as it comes.
  function aloud(c) {
    var p = add(el('p')), text = '', at = 0, looks = [], rest = el('span', '', 'rest'), entry = { role: 'assistant', text: '' }, me = { said: false, entry: entry }, out;
    p.lang = c; history.push(entry); hush();
    function show() { rest.textContent = text.slice(at); p.replaceChildren(text.slice(0, at), rest); keepUp(); }
    if (typing || !talking || (c !== 'en' && !Voice.has(tag(c)))) { at = Infinity; read = 1; }
    else {
      set('speaking'); read = 0;
      out = Voice.open(function () { if (saying === me) saying = null; if (me.end) me.end(); }, tag(c), function (piece) {
        var i = text.indexOf(piece, at); if (i < 0) return;
        read = at / text.length; at = i + piece.length; show(); feel();
      });
    }
    function feel() { while (looks.length && looks[0][0] < at) Screens.feel(looks.shift()[1]); }   // when those words are read, not when they were written
    me.look = function (mood) { looks.push([text.length, mood]); if (!out) Screens.feel(mood); };
    me.silent = !out;
    me.add = function (s) { text += (text ? ' ' : '') + s; entry.text = text; show(); if (out) out.add(s); };
    me.done = function (then) { me.end = then; if (out) out.end(); else { saying = null; then(); } };
    me.cut = function () { if (out && at < text.length) { entry.text = at ? text.slice(0, at) + ' (interrupted)' : '(interrupted)'; } };
    return saying = me;
  }

  function say(text, aside, spoken, then) {  // spoken: the language of this answer, when it isn't the chosen one. then: what comes after it instead of listening
    then = then || listen;
    var c = spoken || code, p = add(el('p', text)); p.lang = c;
    if (!aside) history.push({ role: 'assistant', text: text });  // private answers are never sent on to the model
    if (typing || !talking) { set(typing ? 'typing' : 'ready'); return; }
    hush(); set('speaking');
    if (c !== 'en' && !Voice.has(tag(c))) {   // the words are on the screen, but nothing here can say them
      $('note').textContent = "This browser has no " + $('lang').selectedOptions[0].textContent + " voice, so please read my answers. Microsoft Edge has voices for more languages."; $('note').hidden = false;
      setTimeout(function () { if (state === 'speaking') then(); }, 1500 + text.length * 60); return;
    }
    var at = 0, rest = el('span', '', 'rest'); read = 0; keepUp();
    Voice.speak(text, then, tag(c), function (piece) {   // what it hasn't read yet is lighter
      var i = text.indexOf(piece, at); if (i < 0) return;
      read = at / text.length; at = i + piece.length; rest.textContent = text.slice(at); p.replaceChildren(text.slice(0, at), rest); keepUp();
    });
  }

  // A step on the screen, read out. It is on the screen already, so it isn't written into the conversation.
  function readStep(step) {
    hush(); silence();
    if (typing || !talking || muted) return;
    if (code !== 'en' && !Voice.has(tag(code))) { listen(); return; }
    set('speaking'); Voice.speak(step, listen, tag(code), function () {});
  }
  // A song or a video. The microphone is off while it plays, or it would answer the singer.
  var begun = null;
  function after(what) {
    clearTimeout(begun);
    if (what === 'wanted') begun = setTimeout(function () { if (state === 'playing') $('hint').textContent = 'If nothing plays, press play on the video.'; }, 6000);
    if (what === 'wanted') { hush(); silence(); Screens.play(); if (talking && !typing) set('playing'); else if (state !== 'typing') set(typing ? 'typing' : 'ready'); }
    else if (what === 'playing') { if (talking && !typing && /listening|muted/.test(state) && !live) { hush(); set('playing'); } else if (/thinking|speaking/.test(state)) Screens.pause(); }
    else if (talking && !typing && (state === 'playing' || what === 'said')) listen();
  }
  function readPhrase(words, c) {
    if (state === 'thinking') return;
    hush(); silence();
    if (!Voice.has(tag(c))) { $('note').textContent = "I have no voice for that language here, so please read it."; $('note').hidden = false; if (talking && !typing) listen(); return; }
    Voice.unlock().then(function () { if (talking && !typing) set('speaking'); Voice.speak(words, function () { if (talking && !typing) listen(); }, tag(c), function () {}); });
  }
  function next(what) { if (what.play) after(what.play); else readStep(what); }   // a step or question to read, or something to play
  Screens.start({ phrase: readPhrase, play: after, ask: function (text, shown) { if (state === 'thinking') return; if (talking || typing) said(text, shown); else start(text); },
    step: function (step) { if (state !== 'thinking') readStep(step); } });

  // ---------------------------------------------------------------- one turn
  function said(text, shown, keepNote) {
    if (state === 'thinking') return;
    var step = shown || pending ? null : Screens.hear(text);
    if (step) { forget(); quiet = ignored = 0; if (step.play) { $('words').value = ''; after(step.play === 'wanted' ? 'wanted' : 'said'); } else readStep(step); return; }
    Screens.turn(); Screens.feel(); Screens.pause(); $('as').hidden = true;
    hush(); silence(); heard(shown || text, true); quiet = ignored = 0;
    var row = $('log').querySelector('.you:last-of-type'), spoken = !typing && !shown;
    var left = $('log').querySelector('.missed'); if (left) left.remove();
    if (keepNote) $('note').hidden = false;
    var mine = ++turn, before = history.slice(-12), form = new FormData(), asked = pending, back = undo, ended = state === 'done';
    history.push({ role: 'user', text: text });
    form.append('csrf', $('csrf').value); form.append('text', text); form.append('lang', code); form.append('history', JSON.stringify(before));
    form.append('pending', JSON.stringify(pending && pending.action)); form.append('undo', JSON.stringify(undo));
    form.append('talk', talkId); form.append('n', sent = mine); if (over) form.append('over', over); over = 0;
    pending = undo = null;  // each yes is used once, even if the call ends before the answer comes back
    if (ended) state = 'thinking'; else set('thinking');   // the list of what we did stays where it is
    var mineToo = request = new AbortController(); request.fixed = !!(asked || back);
    var talk = null, looks = [], screen = false; form.append('stream', '1'); form.append('screen', Screens.about());
    var timer = setTimeout(function () { mineToo.abort(); }, 75000), slow = setTimeout(function () { if (mine === turn && state === 'thinking') $('hint').textContent = 'The AI is slow to answer right now. I\'m still trying.'; }, 6000);
    fetch('/api/talk', { method: 'POST', body: form, signal: mineToo.signal }).then(function (r) {
      if (r.redirected) { location.href = '/login'; throw 0; }
      if (!/json/.test(r.headers.get('content-type') || '')) throw new Error('This page is out of date. Please reload it.');
      if (r.ok && /ndjson/.test(r.headers.get('content-type'))) return lines(r, function (d) {
        if (mine !== turn) return;
        if (d.screen) { screen = true; Screens.show(d.screen, tag(code)); keepUp(); }
        if (d.helper) { $('as').textContent = d.helper.name; $('as').hidden = false; }
        if (d.mood) { if (talk) talk.look(d.mood); else looks.push(d.mood); }
        if (!d.say) return;
        if (!talk) { talk = aloud(code); looks.forEach(talk.look); }
        talk.add(d.say);
      });
      return r.json().then(function (d) { return r.ok ? d : { say: d.detail || 'Something went wrong. Please try again.', keep: true }; });
    }).catch(function (e) {
      if (e === 0) return null;
      // The words may have reached the server, so a change is never sent twice by itself.
      return { say: e instanceof TypeError || e.name === 'AbortError' ? 'I lost the connection. Check your routines before asking again.' : e.message };
    }).then(function (d) {
      clearTimeout(timer); clearTimeout(slow);
      if (!d || mine !== turn) return;
      request = null;
      if (d.heard && row) { row.textContent = d.heard; history.forEach(function (h) { if (h.role === 'user' && h.text === text) h.text = d.heard; }); }
      if (spoken && row) correctable(row);
      if (d.pending && d.pending.do === 'order') Screens.hide();   // the order card says it all
      else if (d.screen && !screen) Screens.show(d.screen, tag(code)); else if (!d.screen && (d.card || /weather|story/.test(Screens.kind()))) Screens.hide();
      var first = (d.mark !== undefined && Screens.mark(d.mark)) || Screens.first();
      if (first && first.play && (typing || !talking)) { after(first.play); first = null; }
      undo = d.done && d.done.undo || null;
      if (d.keep) pending = asked;
      else { pending = d.pending ? { action: d.pending, ready: !!d.card } : null; $('card').replaceChildren(); }
      if (d.card) showCard(d.card);
      if (d.done) showDone(d.done);
      if (d.undone) did.forEach(function (x) { if (x.undo === back) x.gone = true; }); else if (d.done) did.push(d.done);
      if (d.note) { $('note').textContent = d.note; $('note').hidden = false; } else if (!keepNote) $('note').hidden = true;
      (d.runs || []).forEach(follow);
      if (!talk) say(d.say, d.private, d.lang, first && function () { next(first); });
      else {   // most of it has been read out already; what is left may be the app's own words, in another language
        var left = d.rest === undefined ? d.say : d.rest, same = (d.lang || code) === code;
        if (left && same) { talk.add(left); left = ''; }
        if (state === 'speaking') set('speaking');
        talk.done(function () { if (left) say(left, d.private, d.lang, first && function () { next(first); }); else if (first && talking && !typing) next(first); else if (talking && !typing) listen(); else if (!ended) set(typing ? 'typing' : 'ready'); });
      }
      if (ended) { wrapUp(); if (!d.undone) $('hint').textContent = d.say; }
      if (d.sources && d.sources.length) showSources(d.sources);
      keepUp();   // the card may have made it smaller
      if (typing) $('words').focus();
    });
  }

  // Reads the answer line by line; the last line is the whole of it.
  function lines(r, piece) {
    var reader = r.body.getReader(), decode = new TextDecoder(), rest = '', last = null;
    function take(line) { if (!line.trim()) return; var d = JSON.parse(line); if (d.end || 'error' in d) last = d; else piece(d); }
    return reader.read().then(function next(x) {
      rest += x.done ? '' : decode.decode(x.value, { stream: true });
      var all = rest.split('\n'); rest = all.pop(); all.forEach(take);
      if (!x.done) return reader.read().then(next);
      take(rest);
      if (last && last.login) { location.href = '/login'; throw 0; }
      if (!last) throw new TypeError('cut off');
      return last.end || { say: last.error, keep: true };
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
    talking = false; muted = false; quiet = 0; hush(); silence(); excuse = queued = ''; calls++;
    clearTimeout(idle); if (near || window.Live) { near = false; if (window.Live) Live.close(); }
    if (picky) { ears = false; Ears.close(); }  // also when it was still being switched on
    $('mute').setAttribute('aria-pressed', 'false'); $('mute').textContent = 'Mute';
    set(next || 'ready', title, hint);
  }
  function start(first) {  // first: an idea that was tapped, said for the person
    var live_ = window.Live && Live.can && (body.dataset.live || '').split(' ').indexOf(code) >= 0;
    if (!Recognition && !live_) { type(true, "This browser can't listen, so please type to me. Chrome, Edge and Safari can."); if (first) said(first); return; }
    talking = true; typing = ended = false; quiet = 0;
    if (state === 'blocked') $('card').replaceChildren();
    var unlocked = Voice.unlock(), ready = unlocked;   // on the tap itself: phones require that
    var call = ++calls;
    if (live_) {
      set('thinking', 'One moment', "I'm turning on the microphone.");
      ready = Promise.all([Live.open(ON, code), ready]).then(function () { if (call === calls) near = true; }, function (e) {
        if (call !== calls) return;
        if (e && e.name === 'NotAllowedError') { stop('blocked'); return; }
        if (e && e.name === 'NotFoundError') { stop('blocked', 'I can\'t find a microphone', 'Connect one, or type to me instead.'); return; }
        if (!Recognition) { type(true, 'Listening isn\'t available right now, so please type to me.'); return; }
        return picky ? others() : null;
      });
    } else if (picky) ready = others();
    function others() {   // the browser listens, and the server only checks whose voice it is
      set('thinking', 'One moment', "I'm turning on the microphone.");
      return Promise.all([Ears.open(), unlocked]).then(function () { if (call === calls) { ears = true; Ears.rest(); } }, function (e) {
        if (call !== calls) return;
        if (e && e.name === 'NotAllowedError') { stop('blocked'); return; }
        $('note').textContent = "I can't check whose voice it is right now, so I may hear other people too."; $('note').hidden = false;
      });
    }
    ready.then(function () { if (call !== calls || !talking) return; if (first) { state = 'ready'; said(first); } else if (history.length) { silence(); listen(); } else say(HELLO[code] ? HELLO[code].replace('{n}', body.dataset.name) : 'Hey ' + body.dataset.name + "! What's on your mind?"); });
  }
  function type(on, why) {
    stop('ready'); typing = on;
    $('mode').lastElementChild.textContent = on ? 'Talk' : 'Type'; $('mode').classList.toggle('typing', on);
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
  (function () {   // going on with a past talk
    var old = JSON.parse($('earlier').textContent);
    if (!old || !old.turns.length) return;
    history_.replaceState(null, '', '/talk'); talkId = old.id; turn = old.last; speakIn(old.lang);
    old.turns.forEach(function (t) {
      add(el('p', t.asked, 'you')); history.push({ role: 'user', text: t.asked });
      if (!t.answered) return;
      add(el('p', t.answered)); if (!t.private) history.push({ role: 'assistant', text: t.answered });   // private answers are never sent on to the model
    });
    set('ready', "Let's go on", 'Tap and talk, or type to me.');
  })();
  (function () {  // from the Skills page: the start of a request, for the person to finish and send
    var ask = new URLSearchParams(location.search).get('ask');
    if (!ask) return;
    history_.replaceState(null, '', '/talk'); type(true); $('words').value = ask.slice(0, 300); $('words').focus();
  })();
  function interrupt() {
    if (state !== 'speaking') return;
    if (saying) saying.cut();
    if (request) { turn++; request.abort(); request = null; }   // the rest of an answer they don't want
    silence(); listen();
  }
  function cancel() {   // the words may already have reached the server, so say so when it was a yes
    if (!request) { stop('ready'); return; }
    turn++; request.abort(); request = null; $('card').replaceChildren();
    $('note').textContent = 'I stopped. If you had just said yes, check your routines: it may already be done.'; $('note').hidden = false;
    listen();
  }
  $('start').addEventListener('click', function () {
    if (state === 'listening' && near) Live.tell({ done: true });
    else if (state === 'listening') { if (rec) rec.finish(); }
    else if (state === 'speaking' && talking) interrupt();
    else if (state === 'playing') { Screens.pause(); if (muted) { $('mute').click(); } listen(); }
    else if (state === 'thinking') cancel();
    else if (state === 'muted') $('mute').click();
    else start();
  });
  $('ideas').addEventListener('click', function (e) { var b = e.target.closest('button'); if (b) start(b.textContent); });
  $('again').addEventListener('click', function () { start(); setTimeout(function () { $('start').focus(); }, 60); });
  $('more').addEventListener('click', function () { $('voiceNote').showModal(); });
  $('end').addEventListener('click', function () {
    turn++; ended = true; if (request) { request.abort(); request = null; }
    Screens.feel(); pending = null; $('as').hidden = true; talking = false; Screens.hide(); stop('ready', 'Talk to you soon', body.hasAttribute('data-keep') ? "You'll find this talk under Past talks." : "I don't keep what we said.");
    if (did.length) { wrapUp(); $('again').focus(); } else $('start').focus();
  });
  $('bird').addEventListener('click', interrupt);
  $('mode').addEventListener('click', function () { if (typing) { type(false); start(); } else type(true); });
  $('mute').addEventListener('click', function () {
    muted = !muted;
    $('mute').setAttribute('aria-pressed', String(muted)); $('mute').textContent = muted ? 'Unmute' : 'Mute';
    if (muted && state === 'listening') { hush(); set('muted'); } else if (!muted && state === 'muted') listen();
  });
  $('type').addEventListener('submit', function (e) {
    e.preventDefault();
    var text = $('words').value.trim();
    if (text && state !== 'thinking') { $('words').value = ''; said(text); }
  });
  // Leaving the page or the app switches the microphone off.
  // Behind another window I finish what they asked. I only stop listening, and only when they stay away.
  var away = null;
  function leave() {
    if (!document.hidden || !talking) return;
    if (judging || /thinking|speaking|playing/.test(state) || (live && live.textContent)) { away = setTimeout(leave, 2000); return; }
    stop('paused');
  }
  document.addEventListener('visibilitychange', function () { clearTimeout(away); if (document.hidden && talking) away = setTimeout(leave, 15000); });
  window.addEventListener('pagehide', function () { stop('ready'); });
})();
