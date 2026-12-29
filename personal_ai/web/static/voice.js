/* Speaking. The assistant's own voice from the server when it is set up, else the most natural one the device has.
   Voice.speak(text, done) reads it out; Voice.stop() ends it; Voice.unlock() must run on a tap (phones require that). */
(function () {
  var own = !!(document.body && document.body.hasAttribute('data-own-voice')), synth = window.speechSynthesis;
  var Ctx = window.AudioContext || window.webkitAudioContext, ctx = null, turn = 0, source = null, loads = null;
  var lang = /^en\b/i.test(navigator.language || '') ? navigator.language : 'en-US';

  // Sentences, joined so that no piece is very short: a voice needs a few words to sound natural.
  function pieces(text) {
    var out = [];
    (text.match(/[^.!?।\n]+[.!?।]*["”']?\s*/g) || [text]).forEach(function (s) {
      var last = out.length - 1;
      if (last >= 0 && (out[last].length < 40 || s.trim().length < 12) && out[last].length + s.length < 280) out[last] += s; else out.push(s);
    });
    return out.reduce(function (all, p) {
      while (p.length > 500) { var at = p.lastIndexOf(' ', 500); at = at > 0 ? at : 500; all.push(p.slice(0, at)); p = p.slice(at); }
      if (/[\p{L}\p{N}]/u.test(p)) all.push(p.trim());
      return all;
    }, []);
  }

  // The best voice for a language such as hi-IN, or nothing when this device has none.
  function best(lang) {
    var base = lang.slice(0, 2).toLowerCase();
    var score = function (v) {
      return (/natural|neural|premium|enhanced|siri/i.test(v.name) ? 8 : 0) + (/google/i.test(v.name) ? 5 : 0) + (v.lang.replace('_', '-') === lang ? 2 : 0) +
        (/samantha|ava|zoe|serena|karen|daniel|aria|jenny/i.test(v.name) ? 1 : 0) - (/compact|espeak|eloquence|fred|albert|zarvox/i.test(v.name) ? 9 : 0);
    };
    return (synth ? synth.getVoices() : []).filter(function (v) { return v.lang.slice(0, 2).toLowerCase() === base; }).sort(function (a, b) { return score(b) - score(a); })[0];
  }
  if (synth) synth.getVoices();  // some browsers load the list only when asked

  function load(text, signal) {
    var form = new FormData(), csrf = document.querySelector('#csrf, [name=csrf]');
    form.append('csrf', csrf ? csrf.value : ''); form.append('text', text);
    return fetch('/api/talk/voice', { method: 'POST', body: form, signal: signal }).then(function (r) {
      if (!r.ok || !/audio/.test(r.headers.get('content-type') || '')) throw new Error('no voice');
      return r.arrayBuffer();
    }).then(function (b) { return new Promise(function (ok, no) { ctx.decodeAudioData(b, ok, no); }); });
  }

  function speak(text, done, tag, reading) {  // reading(piece): called as each piece begins
    stop();
    tag = tag && !/^en/.test(tag) ? tag : lang;
    var mine = turn, list = pieces(text), i = 0;
    function finish() { if (mine === turn && done) done(); }

    function device() {  // one piece at a time, with a timer for browsers that never report the end
      if (mine !== turn) return;
      if (!synth) { setTimeout(finish, 1200); return; }
      if (i >= list.length) { finish(); return; }
      var part = list[i++]; if (reading) reading(part);
      var over = false, u = Voice.last = new SpeechSynthesisUtterance(part), v = best(tag), timer;
      var go = function () { if (!over) { over = true; clearTimeout(timer); device(); } };
      if (v) u.voice = v;
      u.lang = v ? v.lang : tag; u.onend = u.onerror = go;
      timer = setTimeout(go, 3000 + part.length * 130);
      synth.speak(u);
    }

    if (!own || !/^en/i.test(tag) || !ctx || ctx.state !== 'running') { device(); return; }
    loads = new AbortController();
    var signal = loads.signal, patience = null;
    var fetchPiece = function (n) { var p = n < list.length ? load(list[n], signal) : null; if (p) p.catch(function () {}); return p; };
    var next = fetchPiece(0);
    (function play() {
      if (mine !== turn) return;
      if (!next) { finish(); return; }
      var gaveUp = false, now = next;
      patience = setTimeout(function () { gaveUp = true; if (mine === turn) { loads.abort(); own = false; device(); } }, 12000);
      now.then(function (sound) {
        clearTimeout(patience);
        if (gaveUp || mine !== turn) return;
        if (reading) reading(list[i]);
        i++; next = fetchPiece(i);   // the next piece is made while this one plays
        source = ctx.createBufferSource(); source.buffer = sound; source.connect(ctx.destination);
        source.onended = function () { setTimeout(play, 90); };
        source.start();
      }, function () { clearTimeout(patience); if (!gaveUp && mine === turn) device(); });
    })();
  }

  function stop() {
    turn++;
    if (loads) { loads.abort(); loads = null; }
    if (source) { source.onended = null; try { source.stop(); } catch (e) {} source = null; }
    if (synth) synth.cancel();
  }

  function unlock() {
    if (own && Ctx && synth) synth.speak(new SpeechSynthesisUtterance(''));  // for languages the server's voice can't speak
    if (own && Ctx) { ctx = ctx || new Ctx(); return ctx.state === 'running' ? Promise.resolve() : ctx.resume().catch(function () {}); }
    if (synth) synth.speak(new SpeechSynthesisUtterance(''));
    return Promise.resolve();
  }
  var Voice = window.Voice = { speak: speak, stop: stop, unlock: unlock, can: !!synth || (own && !!Ctx), pieces: pieces, has: function (tag) { return !!best(tag); } };
})();
