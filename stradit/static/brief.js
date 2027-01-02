/* Reads the brief aloud, only with a voice that is on this device: others would send the words to a voice service. */
(function () {
  var speak = window.speechSynthesis, b = document.getElementById('aloud'), note = document.getElementById('aloud-note'), on = false;
  if (!speak || !b) return;
  function voice() { var all = speak.getVoices().filter(function (v) { return v.localService && /^en/i.test(v.lang); }); return all.find(function (v) { return v.lang === 'en-IN'; }) || all.find(function (v) { return v.default; }) || all[0]; }
  function ready() { b.hidden = !voice(); }
  function stop() { on = false; speak.cancel(); b.textContent = 'Read it to me'; }
  b.addEventListener('click', function () {
    if (on) return stop();
    var all = [].map.call(document.querySelectorAll('#words li'), function (li) { return li.textContent; }), v = voice();
    speak.cancel(); on = true; b.textContent = 'Stop reading'; note.textContent = '';
    all.forEach(function (words, i) {
      var u = new SpeechSynthesisUtterance(words); u.voice = v; u.lang = v.lang;
      u.onerror = function (e) { if (on && !/cancel|interrupt/.test(e.error)) { stop(); note.textContent = "I couldn't read it aloud here."; } };
      if (i === all.length - 1) u.onend = stop;
      speak.speak(u);
    });
  });
  speak.addEventListener('voiceschanged', ready); window.addEventListener('pagehide', function () { speak.cancel(); }); ready();
})();
