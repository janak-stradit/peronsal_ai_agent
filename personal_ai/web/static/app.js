/* Behaviour for the assistant pages. Everything here is an extra: the pages work without it. */
(function () {
  var root = document.documentElement, $ = function (id) { return document.getElementById(id); };
  var installedApp = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(function () {});

  // Offline: say so, and switch off what cannot work.
  function offline(on) {
    root.toggleAttribute('data-offline', on);
    document.querySelectorAll('form button, form input:not([type=hidden])').forEach(function (el) { el.disabled = on; });
  }
  if (root.hasAttribute('data-offline') || !navigator.onLine) offline(true);
  window.addEventListener('offline', function () { offline(true); });
  window.addEventListener('online', function () { location.reload(); });

  // Results on the way: refresh, but never while someone is typing or listening.
  if (document.body.dataset.running) setInterval(function () {
    var ask = $('ask'), at = document.activeElement;
    var busy = (ask && ask.value) || (at && at.matches('input, textarea, select')) || (read && read.textContent === 'Stop reading');
    var url = new URL(location.href); url.searchParams.delete('msg');
    if (!busy && navigator.onLine) location.replace(url);
  }, 4000);

  // Show or hide what was typed in a password field.
  document.querySelectorAll('input[type=password]').forEach(function (input) {
    var wrap = document.createElement('div'), b = document.createElement('button');
    wrap.className = 'pw-wrap'; input.before(wrap); wrap.append(input, b);
    b.type = 'button'; b.className = 'text-btn'; b.textContent = 'Show'; b.setAttribute('aria-label', 'Show password');
    b.addEventListener('click', function () {
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      b.textContent = show ? 'Hide' : 'Show'; b.setAttribute('aria-label', b.textContent + ' password');
    });
  });

  document.querySelectorAll('[data-copy]').forEach(function (b) {
    var label = b.textContent;
    b.addEventListener('click', function () {
      if (!navigator.clipboard) { b.textContent = 'Select the text to copy it'; return; }
      navigator.clipboard.writeText(b.dataset.copy).then(function () { b.textContent = 'Copied'; },
        function () { b.textContent = "Couldn't copy"; });
      setTimeout(function () { b.textContent = label; }, 1600);
    });
  });

  // Long results start folded.
  document.querySelectorAll('.result-body').forEach(function (body) {
    if (body.scrollHeight < 520) return;
    body.classList.add('folded');
    var b = document.createElement('button');
    b.type = 'button'; b.className = 'text-btn'; b.textContent = 'Show all'; b.setAttribute('aria-expanded', 'false');
    b.addEventListener('click', function () {
      var folded = body.classList.toggle('folded');
      b.textContent = folded ? 'Show all' : 'Show less'; b.setAttribute('aria-expanded', String(!folded));
    });
    body.after(b);
  });

  // On phones the second row of links scrolls: start with the current one in view.
  var here = document.querySelector('.admin-nav [aria-current]');
  if (here) here.parentNode.scrollLeft = here.offsetLeft - 20;

  // Read it to me.
  var read = $('readAloud');
  if (read && window.Voice && Voice.can) {
    var reading = false;
    read.hidden = false;
    var stop = function () { reading = false; Voice.stop(); read.textContent = 'Read it to me'; };
    read.addEventListener('click', function () {
      if (reading) { stop(); return; }
      var parts = [];
      document.querySelectorAll('[data-read]').forEach(function (el) {
        var lines = el.querySelectorAll('h2, h3, p, li');
        (lines.length ? Array.from(lines) : [el]).forEach(function (l) { var t = l.textContent.trim(); if (t) parts.push(/[.!?:]$/.test(t) ? t : t + '.'); });
      });
      reading = true; read.textContent = 'Stop reading';
      Voice.unlock().then(function () { if (reading) Voice.speak(parts.join(' '), stop); });
    });
    window.addEventListener('pagehide', function () { Voice.stop(); });
  }

  // Install.
  var card = $('installCard'), now = $('installNow'), prompt = null, dismissed = false;
  try { dismissed = localStorage.getItem('pai_install_later') === '1'; } catch (e) {}
  if (card && !installedApp && !dismissed) card.hidden = false;
  if ($('installLater')) $('installLater').addEventListener('click', function () {
    card.hidden = true;
    try { localStorage.setItem('pai_install_later', '1'); } catch (e) {}
  });
  if (installedApp && $('installed')) $('installed').hidden = false;
  window.addEventListener('beforeinstallprompt', function (e) {
    if (!now) return;
    e.preventDefault(); prompt = e; now.hidden = false;
  });
  if (now) now.addEventListener('click', function () { if (prompt) { prompt.prompt(); prompt = null; now.hidden = true; } });
  window.addEventListener('appinstalled', function () { if (card) card.hidden = true; if ($('installed')) $('installed').hidden = false; });
})();
