/* Speaking. The assistant's own voice from the server when it is set up, else the most natural one the device has.
   Voice.speak(text, done) reads it out; Voice.open(done) does so for an answer that is still being written; Voice.stop() ends it; Voice.unlock() must run on a tap (phones require that). */
(function () {
  var own = (document.body && document.body.getAttribute('data-own-voice') || '').split(' ').filter(Boolean), synth = window.speechSynthesis;
  var Ctx = window.AudioContext || window.webkitAudioContext, ctx = null, gain = null, turn = 0, source = null, loads = null;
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

  function served(tag) { return own.indexOf(tag.slice(0, 2).toLowerCase()) >= 0; }   // the server has a voice for it
  function load(text, signal, tag) {
    var form = new FormData(), csrf = document.querySelector('#csrf, [name=csrf]');
    form.append('csrf', csrf ? csrf.value : ''); form.append('text', text); form.append('lang', tag.slice(0, 2).toLowerCase());
    return fetch('/api/talk/voice', { method: 'POST', body: form, signal: signal }).then(function (r) {
      if (!r.ok || !/audio/.test(r.headers.get('content-type') || '')) throw new Error('no voice');
      return r.arrayBuffer();
    }).then(function (b) { return new Promise(function (ok, no) { ctx.decodeAudioData(b, ok, no); }); });
  }

  function speak(text, done, tag, reading) {  // reading(piece): called as each piece begins
    var out = open(done, tag, reading);
    pieces(text).forEach(out.add); out.end();
  }

  // For an answer that is still being written: add() each sentence as it comes, then end().
  function open(done, tag, reading) {
    stop();
    tag = tag && !/^en/.test(tag) ? tag : lang;
    var mine = turn, list = [], sounds = [], i = 0, ended = false, busy = false, patience = null;
    var device = !served(tag) || !ctx || ctx.state !== 'running';
    if (!device) loads = new AbortController();
    function fetchPiece(n) { if (n < list.length && !sounds[n]) { sounds[n] = load(list[n], loads.signal, tag); sounds[n].catch(function () {}); } }
    function go() {
      if (mine !== turn || busy) return;
      if (i >= list.length) { if (ended) { ended = false; if (done) done(); } return; }
      busy = true;
      if (device) byDevice(); else byServer();
    }
    function byDevice() {  // one piece at a time, with a timer for browsers that never report the end
      if (!synth) { i = list.length; setTimeout(function () { busy = false; go(); }, 1200); return; }
      var part = list[i++]; if (reading) reading(part);
      var over = false, u = Voice.last = new SpeechSynthesisUtterance(part), v = best(tag), timer;
      var next = function () { if (!over) { over = true; clearTimeout(timer); busy = false; go(); } };
      if (v) u.voice = v;
      u.lang = v ? v.lang : tag; u.onend = u.onerror = next;
      timer = setTimeout(next, 3000 + part.length * 130);
      synth.speak(u);
    }
    function byServer() {
      var n = i, gaveUp = false; fetchPiece(n);
      var other = function () { gaveUp = true; clearTimeout(patience); if (mine === turn) { device = true; byDevice(); } };
      patience = setTimeout(function () { own = []; if (mine === turn) loads.abort(); other(); }, 12000);
      sounds[n].then(function (sound) {
        clearTimeout(patience);
        if (gaveUp || mine !== turn) return;
        if (reading) reading(list[n]);
        i++; fetchPiece(i);   // the next piece is made while this one plays
        source = ctx.createBufferSource(); source.buffer = sound; source.connect(gain);
        source.onended = function () { setTimeout(function () { busy = false; go(); }, 90); };
        source.start();
      }, function () { if (!gaveUp) other(); });
    }
    return {
      add: function (piece) { if (mine !== turn) return; list.push(piece); if (!device && list.length - 1 <= i) fetchPiece(list.length - 1); go(); },
      end: function () { ended = true; go(); }
    };
  }

  // Quieter while somebody seems to be interrupting, until it is clear that they are.
  function duck(on) { if (gain) gain.gain.setTargetAtTime(on ? .2 : 1, ctx.currentTime, .03); }

  function stop() {
    turn++;
    if (loads) { loads.abort(); loads = null; }
    if (source) { source.onended = null; try { source.stop(); } catch (e) {} source = null; }
    if (synth) synth.cancel();
    duck(false);
  }

  function unlock() {
    if (own.length && Ctx && synth) synth.speak(new SpeechSynthesisUtterance(''));  // for languages the server's voice can't speak
    if (own.length && Ctx) { if (!ctx) { ctx = new Ctx(); gain = ctx.createGain(); gain.connect(ctx.destination); } return ctx.state === 'running' ? Promise.resolve() : ctx.resume().catch(function () {}); }
    if (synth) synth.speak(new SpeechSynthesisUtterance(''));
    return Promise.resolve();
  }
  var Voice = window.Voice = { speak: speak, open: open, duck: duck, stop: stop,
    own: function (tag) { return served(tag || 'en') && !!ctx && ctx.state === 'running'; }, unlock: unlock, can: !!synth || (!!own.length && !!Ctx), pieces: pieces, has: function (tag) { return served(tag) || !!best(tag); } };
})();
