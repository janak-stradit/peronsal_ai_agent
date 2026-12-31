/* Live listening: the microphone stays on during the whole conversation and the server finds the words (see listen.py).
   Live.open(on) starts it; on.start: somebody began to talk; on.sure: and kept talking; on.heard({text, who}); on.nothing;
   on.lost: the connection is gone. Live.tell({on, done}) says what to do; Live.close() lets go of the microphone. */
(function () {
  var Ctx = window.AudioContext || window.webkitAudioContext;
  var can = !!(Ctx && window.AudioWorkletNode && window.WebSocket && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  var stream = null, ctx = null, socket = null, call = 0, open_ = true;

  function open(on, lang) {
    close();
    var mine = ++call, gone = function () { if (mine !== call) throw new Error('closed'); };
    var sound = navigator.mediaDevices.getUserMedia({ audio: {
      echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1
    } }).then(function (s) {
      if (mine !== call) { s.getTracks().forEach(function (t) { t.stop(); }); gone(); }
      stream = s; ctx = new Ctx({ sampleRate: 16000 });
      s.getAudioTracks()[0].onended = function () { if (mine === call) on.lost(); };
      return Promise.all([ctx.audioWorklet.addModule('/static/ears-worklet.js'), ctx.resume()]);
    });
    var line = new Promise(function (ok, no) {
      var ws = socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/api/talk/listen?lang=' + encodeURIComponent(lang || 'en'));
      var ready = false, timer = setTimeout(function () { no(new Error('slow')); ws.close(); }, 6000);
      ws.onmessage = function (e) {
        if (mine !== call) return;
        var d = JSON.parse(e.data);
        if (d.t === 'ready') { ready = true; clearTimeout(timer); ok(); } else if (on[d.t]) on[d.t](d);
      };
      ws.onclose = function () { clearTimeout(timer); if (!ready) no(new Error('refused')); else if (mine === call) on.lost(); };
    });
    line.catch(function () {});
    return Promise.all([sound, line]).then(function () {
      gone();
      var node = new AudioWorkletNode(ctx, 'ears', { processorOptions: { size: 512 } });   // 32 thousandths of a second
      node.port.onmessage = function (e) {
        if (!open_ || !socket || socket.readyState !== 1 || socket.bufferedAmount > 64000) return;
        var out = new Int16Array(e.data.length);
        for (var i = 0; i < out.length; i++) out[i] = Math.max(-1, Math.min(1, e.data[i])) * 32767;
        socket.send(out.buffer);
      };
      ctx.createMediaStreamSource(stream).connect(node); node.connect(ctx.destination);  // it plays nothing, but must be connected to run
    }).catch(function (e) { if (mine === call) close(); throw e; });
  }
  function tell(what) {
    if ('on' in what) { open_ = !!what.on; if (stream) stream.getAudioTracks()[0].enabled = open_; }
    if (socket && socket.readyState === 1) socket.send(JSON.stringify(what));
  }
  function close() {
    call++; open_ = true;
    if (socket) { socket.onclose = socket.onmessage = null; socket.close(); }
    if (stream) stream.getTracks().forEach(function (t) { t.onended = null; t.stop(); });
    if (ctx) ctx.close().catch(function () {});
    stream = ctx = socket = null;
  }
  window.Live = { can: can, open: open, tell: tell, close: close };
})();
