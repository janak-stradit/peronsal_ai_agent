/* What the microphone hears, cleaned by the browser, and whether it was the person.
   Ears.open() asks for the microphone; begin() starts a recording; who() ends it and asks the server whose voice it was;
   rest() switches the microphone off for a while; close() lets go of it. Recordings stay in memory and are then dropped. */
(function () {
  var Ctx = window.AudioContext || window.webkitAudioContext, SECONDS = 30, RATE = 16000;
  // Phones let only one part of a page use the microphone, and listening needs it.
  var phone = /Android|iPhone|iPad|iPod/.test(navigator.userAgent) || (/Mac/.test(navigator.platform) && navigator.maxTouchPoints > 1);
  var can = !phone && !!(Ctx && window.AudioWorkletNode && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  var stream = null, ctx = null, parts = [], size = 0, on = false, opening = null, now = 0;

  function open() {
    if (stream && stream.getAudioTracks()[0].readyState === 'live') return Promise.resolve();
    if (opening) return opening;
    close();
    var mine = opening = navigator.mediaDevices.getUserMedia({ audio: {
      noiseSuppression: true, echoCancellation: true, autoGainControl: true, voiceIsolation: true, channelCount: 1
    } }).then(function (s) {
      if (opening !== mine) { s.getTracks().forEach(function (t) { t.stop(); }); throw new Error('closed'); }
      stream = s; ctx = new Ctx({ sampleRate: RATE });
      return ctx.audioWorklet.addModule('/static/ears-worklet.js');
    }).then(function () {
      if (opening !== mine) throw new Error('closed');
      var node = new AudioWorkletNode(ctx, 'ears');
      node.port.onmessage = function (e) {
        if (!on) return;
        now = Math.sqrt(e.data.reduce(function (sum, v) { return sum + v * v; }, 0) / e.data.length);
        parts.push(e.data); size += e.data.length;
        while (size > SECONDS * ctx.sampleRate) size -= parts.shift().length;
      };
      ctx.createMediaStreamSource(stream).connect(node); node.connect(ctx.destination);  // it plays nothing, but must be connected to run
      return ctx.resume();
    }).then(function () { if (opening === mine) opening = null; }, function (e) { if (opening === mine) { opening = null; close(); } throw e; });
    return mine;
  }
  function track() { return stream && stream.getAudioTracks()[0]; }
  function begin() { parts = []; size = 0; on = true; if (track()) track().enabled = true; }
  function rest() { on = false; parts = []; size = 0; if (track()) track().enabled = false; }
  function close() {
    opening = null; on = false; parts = []; size = 0;
    if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
    if (ctx) ctx.close().catch(function () {});
    stream = ctx = null;
  }

  // The recording as a WAV file, or null when nothing came in.
  function take() {
    var all = new Int16Array(size), at = 0, top = 0;
    parts.forEach(function (p) { for (var i = 0; i < p.length; i++) { var v = Math.max(-1, Math.min(1, p[i])); top = Math.max(top, Math.abs(v)); all[at++] = v * 32767; } });
    on = false; parts = []; size = 0;
    if (!ctx || top < 0.004) return null;
    var head = new DataView(new ArrayBuffer(44)), text = function (o, s) { for (var i = 0; i < s.length; i++) head.setUint8(o + i, s.charCodeAt(i)); };
    text(0, 'RIFF'); head.setUint32(4, 36 + all.byteLength, true); text(8, 'WAVEfmt '); head.setUint32(16, 16, true);
    head.setUint16(20, 1, true); head.setUint16(22, 1, true); head.setUint32(24, ctx.sampleRate, true); head.setUint32(28, ctx.sampleRate * 2, true);
    head.setUint16(32, 2, true); head.setUint16(34, 16, true); text(36, 'data'); head.setUint32(40, all.byteLength, true);
    return new Blob([head, all], { type: 'audio/wav' });
  }

  function send(url, recordings, lang) {
    var form = new FormData(), stopper = new AbortController(), timer = setTimeout(function () { stopper.abort(); }, 8000 * recordings.length);
    form.append('csrf', document.querySelector('#csrf, [name=csrf]').value);
    if (lang) form.append('lang', lang);
    recordings.forEach(function (r, i) { form.append('sound' + (i + 1), r, 'sound.wav'); });
    return fetch(url, { method: 'POST', body: form, signal: stopper.signal }).then(function (r) {
      if (r.redirected || !/json/.test(r.headers.get('content-type') || '')) throw new Error('Please reload this page and try again.');
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || 'Something went wrong. Please try again.'); return d; });
    }).finally(function () { clearTimeout(timer); });
  }
  // me, other, both, unsure; or unknown when it couldn't be checked
  function who(lang) {
    var sound = take();
    return sound ? send('/api/talk/who', [sound], lang).then(function (d) { return d.who; }, function () { return 'unknown'; }) : Promise.resolve('unknown');
  }
  window.Ears = { can: can, open: open, begin: begin, rest: rest, close: close, take: take, level: function () { return on ? now : 0; }, send: send, who: who, track: track };
})();
