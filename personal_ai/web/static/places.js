/* Place fields (input[data-place]): suggestions while typing, and "Use my location".
   data-place="id" collects up to 6 places, one per line, in the textarea with that id.
   The browser asks for permission only when the button is pressed. The position is rounded to
   about 1 km, used once to look up the city name, and never stored. */
(function () {
  function get(url) {
    return fetch(url).then(function (r) { if (!r.ok || r.redirected) throw new Error('failed'); return r.json(); });
  }

  document.querySelectorAll('input[data-place]').forEach(function (input) {
    var wrap = document.createElement('div'), list = document.createElement('ul'), status = document.createElement('p');
    var options = [], active = -1, timer, asked = 0;
    var store = input.dataset.place && document.getElementById(input.dataset.place), chips, hint = input.placeholder;
    var chosen = store ? store.value.split('\n').map(function (s) { return s.trim(); }).filter(Boolean) : [];
    wrap.className = 'place'; input.before(wrap); wrap.append(input, list);
    list.className = 'place-list'; list.id = input.id + '-list'; list.hidden = true;
    list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', 'Matching places');
    status.className = 'place-status'; status.setAttribute('role', 'status');
    input.autocomplete = 'off';
    input.setAttribute('role', 'combobox'); input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', list.id); input.setAttribute('aria-expanded', 'false');

    function close() {
      list.hidden = true; active = -1;
      input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant');
    }
    function draw() {
      store.value = chosen.join('\n');
      input.disabled = chosen.length >= 6; input.placeholder = input.disabled ? 'That is all 6 places' : hint;
      chips.replaceChildren.apply(chips, chosen.map(function (label, n) {
        var chip = document.createElement('span'), x = document.createElement('button');
        chip.className = 'place-chip'; chip.textContent = label;
        x.type = 'button'; x.textContent = '×'; x.setAttribute('aria-label', 'Remove ' + label);
        x.addEventListener('click', function () { chosen.splice(n, 1); draw(); store.dispatchEvent(new Event('change')); input.focus(); });
        chip.append(x); return chip;
      }));
    }
    function take(label) {
      if (!store) { input.value = label; return; }
      input.value = '';
      if (chosen.length < 6 && chosen.indexOf(label) < 0) { chosen.push(label); draw(); store.dispatchEvent(new Event('change')); }
    }
    function pick(label) { asked++; clearTimeout(timer); take(label); status.textContent = ''; close(); }
    if (store) {
      chips = document.createElement('div'); chips.className = 'place-chips'; wrap.before(chips); draw();
      input.form.addEventListener('submit', function () { if (input.value.trim()) take(input.value.trim()); });  // typed, not picked
    }
    function mark(i) {
      active = (i + options.length) % options.length;
      Array.from(list.children).forEach(function (li, n) { li.setAttribute('aria-selected', String(n === active)); });
      input.setAttribute('aria-activedescendant', list.children[active].id);
      list.children[active].scrollIntoView({ block: 'nearest' });
    }
    function show(places) {
      options = places.map(function (p) { return p.label; });
      list.replaceChildren.apply(list, options.map(function (label, n) {
        var li = document.createElement('li');
        li.id = list.id + '-' + n; li.textContent = label;
        li.setAttribute('role', 'option'); li.setAttribute('aria-selected', 'false');
        li.addEventListener('mousedown', function (e) { e.preventDefault(); });  // keep focus in the field
        li.addEventListener('click', function () { pick(label); });
        return li;
      }));
      active = -1; list.hidden = !options.length;
      input.setAttribute('aria-expanded', String(!!options.length));
      status.textContent = options.length ? '' : 'No matching place yet. Check the spelling, or add the country.';
    }

    input.addEventListener('input', function () {
      clearTimeout(timer);
      var q = input.value.trim(), mine = ++asked;
      status.textContent = '';
      if (q.length < 2) { close(); return; }
      timer = setTimeout(function () {
        get('/api/places?q=' + encodeURIComponent(q)).then(function (places) {
          if (mine === asked) show(places);  // ignore answers to older text
        }).catch(function () { if (mine === asked) close(); });
      }, 250);
    });
    input.addEventListener('keydown', function (e) {
      if (list.hidden) {
        if (store && e.key === 'Enter' && input.value.trim()) { e.preventDefault(); pick(input.value.trim()); }
        return;
      }
      if (e.key === 'ArrowDown') { e.preventDefault(); mark(active + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); mark(active < 0 ? options.length - 1 : active - 1); }
      else if (e.key === 'Enter') { e.preventDefault(); pick(options[Math.max(active, 0)]); }
      else if (e.key === 'Escape') close();
    });
    input.addEventListener('blur', close);

    if (navigator.geolocation && window.isSecureContext) {
      var button = document.createElement('button');
      button.type = 'button'; button.className = 'btn-quiet place-here'; button.textContent = 'Use my location';
      wrap.after(button, status);
      button.addEventListener('click', function () {
        var mine = ++asked;
        var finish = function (text) { button.disabled = false; if (mine === asked) status.textContent = text; };
        close(); button.disabled = true;
        status.textContent = 'Finding your city. Your browser may ask for permission.';
        navigator.geolocation.getCurrentPosition(function (pos) {
          get('/api/places/here?lat=' + pos.coords.latitude.toFixed(2) + '&lon=' + pos.coords.longitude.toFixed(2)).then(function (place) {
            if (mine === asked) take(place.label);
            finish(store ? 'Added ' + place.label + '.' : 'This is the city I found. You can change it.');
          }).catch(function () { finish("I couldn't find a city there. Type it instead."); });
        }, function (err) {
          finish(err.code === 1 ? "Location is switched off for this site. Allow it in your browser's site settings, or type your city."
            : "I couldn't get your location. Type your city instead.");
        }, { timeout: 15000, maximumAge: 600000 });
      });
    } else wrap.after(status);
  });
})();
