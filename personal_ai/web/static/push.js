/* Notifications on this device. Loaded on every signed-in page when the server supports them. */
(function () {
  var $ = function (id) { return document.getElementById(id); }, data = document.body.dataset;
  var page = $('alerts'), card = $('alertsCard'), FLAG = 'pai_push_user';
  var able = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  var apple = /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function put(k, v) { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) {} }
  function bytes(key) { return Uint8Array.from(atob((key + '==='.slice((key.length + 3) % 4)).replace(/-/g, '+').replace(/_/g, '/')), function (c) { return c.charCodeAt(0); }); }

  function post(path, fields) {
    var form = new FormData(); form.append('csrf', data.csrf);
    Object.keys(fields).forEach(function (k) { form.append(k, fields[k]); });
    return fetch('/api/push/' + path, { method: 'POST', body: form }).then(function (r) {
      if (r.redirected || !/json/.test(r.headers.get('content-type') || '')) throw new Error('Please reload this page and try again.');
      return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || 'Something went wrong. Please try again.'); return d; });
    });
  }
  function current() { return navigator.serviceWorker.ready.then(function (sw) { return sw.pushManager.getSubscription(); }); }
  function patient(work) {   // some browsers never answer when their push service can't be reached
    return Promise.race([work, new Promise(function (_, no) { setTimeout(function () { no(new Error("Your browser's notification service isn't answering. Check your connection, or try another browser.")); }, 20000); })]);
  }
  function subscribe() {
    return navigator.serviceWorker.ready.then(function (sw) {
      var options = { userVisibleOnly: true, applicationServerKey: bytes(data.pushKey) };
      return sw.pushManager.subscribe(options).catch(function (e) {   // made with an older server key: start again
        if (e.name !== 'InvalidStateError') throw e;
        return sw.pushManager.getSubscription().then(function (s) { return s && s.unsubscribe(); }).then(function () { return sw.pushManager.subscribe(options); });
      });
    });
  }
  function on() {
    return patient(subscribe()).then(function (s) { return post('on', { device: JSON.stringify(s) }).then(function () { put(FLAG, data.user); return s; }); });
  }

  function show(state, title, text) {
    if (!page) return;
    page.dataset.state = state;
    if (title) $('alertTitle').textContent = title;
    if (text) $('alertText').textContent = text;
    $('alertsOn').hidden = state !== 'off'; $('alertsTry').hidden = $('alertsOff').hidden = state !== 'on';
    $('alertsInstall').hidden = state !== 'install'; $('alertsLater').textContent = state === 'on' ? 'Back to Today' : 'Not now';
  }
  function isOn() { show('on', "I'll tell you when it's ready", 'Notifications are on for this device. You\'ll get one short message when a routine finishes.'); }

  if (!able) {
    if (apple) show('install', 'Install me first', 'On iPhone and iPad, notifications work once I\'m on your home screen. Install me, open me from the icon, then come back here.');
    else show('none', "This browser can't show notifications", 'Try Chrome, Edge, Firefox or Safari.');
    if (card && apple && get('pai_push_later') !== '1') card.hidden = false;
  } else if (Notification.permission === 'denied') {
    show('blocked', 'Notifications are blocked', 'To allow them, open the settings for this site in your browser, or for this app on your device, then reload this page.');
  } else {
    // On for this person only: someone else signing in here is asked again.
    if (Notification.permission === 'granted' && get(FLAG) === data.user) {
      isOn();
      var seen = false; try { seen = sessionStorage.getItem(FLAG) === data.user; sessionStorage.setItem(FLAG, data.user); } catch (e) {}
      if (!seen || page) on().catch(function () { if (page) show('off'); });   // renews it after signing in again
    } else {
      show('off');
      if (card && get('pai_push_later') !== '1') card.hidden = false;
    }
  }
  if ($('alertsNotNow')) $('alertsNotNow').addEventListener('click', function () { card.hidden = true; put('pai_push_later', '1'); });
  if (!page) return;

  function busy(b, work) {
    var label = b.textContent;
    b.disabled = true; b.textContent = 'One moment…';
    work().catch(function (e) { $('alertText').textContent = e.name === 'AbortError' ? "Your browser couldn't reach its notification service. Check your connection and try again." : e.message; })
      .then(function () { b.disabled = false; b.textContent = label; });
  }
  $('alertsOn').addEventListener('click', function () {
    busy(this, function () {
      return Notification.requestPermission().then(function (answer) {
        if (answer === 'granted') return on().then(isOn);
        if (answer === 'denied') show('blocked', 'Notifications are blocked', 'To allow them, open the settings for this site in your browser, or for this app on your device, then reload this page.');
      });
    });
  });
  $('alertsOff').addEventListener('click', function () {
    busy(this, function () {
      return current().then(function (s) {
        return s && post('off', { endpoint: s.endpoint }).then(function () { return s.unsubscribe(); });
      }).then(function () { put(FLAG, null); show('off', 'Notifications are off', 'You can turn them on again at any time.'); });
    });
  });
  $('alertsTry').addEventListener('click', function () {
    busy(this, function () {
      return current().then(function (s) { return post('try', { endpoint: s ? s.endpoint : '' }); })
        .then(function () { $('alertText').textContent = "Sent. If you don't see it, check that your device allows notifications from this browser."; });
    });
  });
})();
