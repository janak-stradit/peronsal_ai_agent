/* The YouTube player on the Talk page. It is YouTube's own player in a frame: we only tell it to play or pause, and hear what it does.
   No script of YouTube's runs in our page. Player.make(id, title, on) gives the frame; on(what) hears "playing", "paused", "ended" or "refused". */
(function () {
  var HOME = 'https://www.youtube-nocookie.com', frame = null, on = null, last = null, knock = null;
  function tell(what) { if (frame && frame.contentWindow) frame.contentWindow.postMessage(JSON.stringify(what), HOME); }
  function order(name, args) { tell({ event: 'command', func: name, args: args || [] }); }
  function make(id, title, hear) {
    drop();
    frame = document.createElement('iframe'); on = hear; last = null;
    frame.title = 'YouTube player: ' + title; frame.allow = 'autoplay; encrypted-media; fullscreen; picture-in-picture'; frame.allowFullscreen = true;
    frame.referrerPolicy = 'strict-origin-when-cross-origin';   // YouTube plays nothing for a page that doesn't say where it is
    frame.src = HOME + '/embed/' + encodeURIComponent(id) + '?enablejsapi=1&playsinline=1&rel=0&origin=' + encodeURIComponent(location.origin);
    frame.addEventListener('load', function () {   // it answers only after this, and sometimes isn't ready for the first one
      var tries = 0; clearInterval(knock);
      knock = setInterval(function () { if (last !== null || ++tries > 20) { clearInterval(knock); return; } tell({ event: 'listening', id: 1 }); }, 250);
    });
    return frame;
  }
  function drop() { clearInterval(knock); if (frame) frame.remove(); frame = on = null; }
  window.addEventListener('message', function (e) {
    if (!frame || e.origin !== HOME || e.source !== frame.contentWindow) return;
    var d; try { d = JSON.parse(e.data); } catch (x) { return; }
    if (!d) return;
    if (last === null) { last = -2; order('addEventListener', ['onStateChange']); order('addEventListener', ['onError']); if (on) on('ready'); }
    if (d.event === 'onError') { if (on) on('refused'); return; }
    var s = d.event === 'onStateChange' ? d.info : d.event === 'infoDelivery' && d.info ? d.info.playerState : undefined;
    if (typeof s !== 'number' || s === last) return;
    last = s;
    if (on && (s === 0 || s === 1 || s === 2)) on(s === 0 ? 'ended' : s === 1 ? 'playing' : 'paused');
  });
  window.Player = { make: make, drop: drop, play: function () { order('playVideo'); }, pause: function () { order('pauseVideo'); } };
})();
