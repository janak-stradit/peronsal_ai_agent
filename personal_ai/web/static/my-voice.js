/* Teaching the assistant one person's voice: three sentences, then a try. */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var lines = JSON.parse($('mvSentences').textContent), known = $('myVoice').dataset.known === 'yes', takes = [], meter = null, onDone = null, limit = null;
  function tell(title, text) { $('mvTitle').textContent = title; $('mvText').textContent = text; }
  function idle(again) {
    clearInterval(meter); clearTimeout(limit); onDone = null; Ears.close();
    $('mvRead').hidden = true; $('mvActions').hidden = false; $('mvDone').disabled = false;
    $('mvStart').textContent = known ? 'Teach me again' : 'Teach me your voice'; $('mvTry').hidden = $('mvForget').hidden = !known;
    if (again) $('mvStart').focus();
  }
  function failed(e) {
    idle(true);
    if (e.name === 'NotAllowedError') tell("I can't hear you yet", 'Press the icon next to the address, allow the microphone, and try again.');
    else if (e.name === 'NotFoundError') tell("I can't find a microphone", 'Connect one and try again.');
    else tell("That didn't work", e.message || 'Please try again.');
  }
  function record(step, line, done) {
    $('mvRead').hidden = false; $('mvActions').hidden = true; $('mvStep').textContent = step; $('mvLine').textContent = line;
    $('mvDone').disabled = false; $('mvDone').focus(); Ears.begin();
    clearInterval(meter); meter = setInterval(function () { $('mvLevel').value = Math.min(1, Ears.level() * 6); }, 100);
    clearTimeout(limit); limit = setTimeout(finish, 15000);
    onDone = done;
  }
  function finish() {
    if (!onDone) return;
    var done = onDone; onDone = null; clearTimeout(limit); clearInterval(meter); $('mvLevel').value = 0; $('mvDone').disabled = true;
    done();
  }
  function next() {
    record('Sentence ' + (takes.length + 1) + ' of ' + lines.length + '. Read it aloud in your normal voice, then press the button.', lines[takes.length], function () {
      var sound = Ears.take();
      if (!sound) { failed(new Error("I didn't hear anything. Check that the right microphone is on.")); return; }
      takes.push(sound);
      if (takes.length < lines.length) { next(); return; }
      tell('One moment', "I'm learning your voice.");
      Ears.send('/my-voice/learn', takes).then(function () {
        known = true; idle(); tell('I know your voice now', 'From now on I ignore other people when we talk. Try it, and ask somebody else to try it too.'); $('mvTry').focus();
      }).catch(failed);
    });
  }
  $('mvDone').addEventListener('click', finish);
  $('mvStart').addEventListener('click', function () { takes = []; Ears.open().then(function () { tell('Read this to me', 'A quiet room works best, with nobody else talking.'); next(); }).catch(failed); });
  $('mvTry').addEventListener('click', function () {
    Ears.open().then(function () {
      record('Say anything for a few seconds, then press the button.', '“What\'s the weather like tomorrow?”', function () {
        Ears.who().then(function (who) {
          idle();
          var said = { me: ["That's you", 'I would have listened.'], other: ["That's not you", 'I would have ignored this. If it was you, teach me again with the microphone you normally use.'],
            both: ['I heard two people', 'I would have asked you to say it again.'], unsure: ["I'm not sure", 'That was too short to tell. Try a longer sentence.'] }[who] || ["I couldn't check", "I didn't hear anything, or the check isn't available right now."];
          tell(said[0], said[1]); $('mvTry').focus();
        });
      });
    }).catch(failed);
  });
  window.addEventListener('pagehide', function () { Ears.close(); });
  if (!Ears.can) { $('mvStart').disabled = true; $('mvTry').hidden = true; tell('This needs a computer', "Browsers on phones don't let me check the voice while I listen. Open this page in Chrome or Edge on a computer."); }
})();
