/* Four in a row, stone paper scissors, guess my number and snakes and ladders. X is the person, O the assistant, as in game.js.
   Each game has deal(level, starts), put(move), read(words) and about(). What to say comes back as {say: [[words in our languages, values], …], end: 'X', 'O', '=' or ''}.
   Nothing here touches the page or asks the AI; screens.js draws it and reads it out. */
(function () {
  function any(n) { return Math.floor(Math.random() * n); }

  // ---- numbers, said or written
  var DIGITS = ['०१२३४५६७८९', '૦૧૨૩૪૫૬૭૮૯', '০১২৩৪৫৬৭৮৯', '௦௧௨௩௪௫௬௭௮௯', '౦౧౨౩౪౫౬౭౮౯'];
  var ONES = 'zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen'.split('|'), TENS = '||twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety'.split('|');
  var SMALL = ['', 'एक|એક|এক|ஒன்று|ఒకటి|uno|un|une|eins|first', 'to|too|दो|બે|दोन|দুই|இரண்டு|రెండు|dos|deux|zwei|second', 'तीन|ત્રણ|তিন|மூன்று|మూడు|tres|trois|drei|third', 'for|fore|चार|ચાર|চার|நான்கு|నాలుగు|cuatro|quatre|vier|fourth',
    'पांच|पाँच|પાંચ|पाच|পাঁচ|ஐந்து|ఐదు|cinco|cinq|fünf|fifth', 'छह|छः|छे|છ|सहा|ছয়|ஆறு|ఆరు|seis|sechs|sixth', 'सात|સાત|সাত|ஏழு|ఏడు|siete|sept|sieben|seventh', 'ate|आठ|આઠ|আট|எட்டு|ఎనిమిది|ocho|huit|acht', 'नौ|નવ|नऊ|নয়|ஒன்பது|తొమ్మిది|nueve|neuf|neun', 'दस|દસ|दहा|দশ|பத்து|పది|diez|dix|zehn'].map(function (w) { return w.split('|'); });
  function plain(text) {
    var t = text.toLowerCase().replace(/[.,!?।…"“”-]/g, ' ');
    DIGITS.forEach(function (d) { t = t.replace(/./gu, function (c) { var i = d.indexOf(c); return i < 0 ? c : String(i); }); });
    return t.replace(/\s+/g, ' ').trim();
  }
  function number(text) {   // the number these words are, or -1 when they say something else too
    var t = plain(text).replace(/ (?:please|में|પર|માં|मध्ये|वाला)$/, '');
    for (var was; was !== t;) { was = t; t = t.replace(/^(?:ok|okay|now|so|um|maybe|is it|is the number|it's|it is|i think|i say|i guess|my guess is|my number is|i take|i'll take|i'll go|i choose|i go|drop it|drop|put it|put|play|go|in|on|into|the|number|column|row|slot|क्या|कॉलम|नंबर|કૉલમ|નંબર) (?=.)/, ''); }
    t = t.replace(/ (?:column|one)$/, function (m, i, all) { return m === ' one' && TENS.indexOf(all.slice(0, i)) > 1 ? m : ''; });
    if (/^\d{1,3}$/.test(t)) return +t;
    if (/^(?:a |one )?hundred$/.test(t)) return 100;
    var w = t.split(' '), i = ONES.indexOf(t), ten = TENS.indexOf(w[0]);
    if (i >= 0) return i;
    if (ten > 1) return w.length === 1 ? ten * 10 : w.length === 2 && ONES.indexOf(w[1]) > 0 && ONES.indexOf(w[1]) < 10 ? ten * 10 + ONES.indexOf(w[1]) : -1;
    return SMALL.findIndex(function (s) { return s.indexOf(t) >= 0 && t; });
  }

  // ---- four in a row: seven columns, six high; cell = column * 6 + height
  var W = 7, H = 6, FOURS = [], ORDER = [3, 2, 4, 1, 5, 0, 6], DEEP = { easy: 1, normal: 2, hard: 5 }, SLIP = { easy: 0.45, normal: 0.22, hard: 0 };
  for (var c = 0; c < W; c++) for (var r = 0; r < H; r++) [[1, 0], [0, 1], [1, 1], [1, -1]].forEach(function (d) {
    var all = [0, 1, 2, 3].map(function (k) { return [c + d[0] * k, r + d[1] * k]; });
    if (all.every(function (p) { return p[0] < W && p[1] >= 0 && p[1] < H; })) FOURS.push(all.map(function (p) { return p[0] * H + p[1]; }));
  });
  var AT = Array.from({ length: W * H }, function (_, i) { return FOURS.filter(function (f) { return f.indexOf(i) >= 0; }); });
  function top(b, col) { for (var k = 0; k < H; k++) if (!b[col * H + k]) return col * H + k; return -1; }
  function made(b, i) { return AT[i].find(function (f) { return b[f[0]] === b[i] && b[f[1]] === b[i] && b[f[2]] === b[i] && b[f[3]] === b[i]; }); }
  function likes(b) {   // how good it looks for O when it isn't decided
    var sum = 0;
    FOURS.forEach(function (f) { var x = 0, o = 0; f.forEach(function (i) { if (b[i] === 'X') x++; else if (b[i] === 'O') o++; }); if (!x && o) sum += o * o * o; else if (!o && x) sum -= x * x * x; });
    return sum;
  }
  function search(b, who, deep, low, high) {
    if (!deep) return likes(b);
    var best = null;
    for (var n = 0; n < W; n++) {
      var i = top(b, ORDER[n]); if (i < 0) continue;
      b[i] = who; var w = made(b, i) ? (who === 'O' ? 1e5 + deep : -1e5 - deep) : search(b, who === 'O' ? 'X' : 'O', deep - 1, low, high); b[i] = '';
      if (best === null || (who === 'O' ? w > best : w < best)) best = w;
      if (who === 'O') low = Math.max(low, best); else high = Math.min(high, best);
      if (low >= high) break;
    }
    return best === null ? 0 : best;
  }
  function choose(board, level) {   // a column for O
    var b = board.slice(), open = ORDER.filter(function (c) { return top(b, c) >= 0; });
    if (Math.random() < SLIP[level]) return open[any(open.length)];
    var best = -Infinity, pick = open[0];
    open.forEach(function (c) { var i = top(b, c); b[i] = 'O'; var w = made(b, i) ? 1e6 : search(b, 'X', DEEP[level], best, Infinity); b[i] = ''; if (w > best) { best = w; pick = c; } });
    return pick;
  }
  var four = {
    YOURS: { en: "You're yellow. Pick a column, 1 to 7.", hi: 'आप पीले हैं। 1 से 7 तक कोई कॉलम चुनिए।', gu: 'તમે પીળા છો. 1 થી 7 માંથી કૉલમ પસંદ કરો.', mr: 'तुम्ही पिवळे आहात. 1 ते 7 मधला कॉलम निवडा.', bn: 'আপনি হলুদ। ১ থেকে ৭ এর একটি কলাম বাছুন।', ta: 'நீங்கள் மஞ்சள். 1 முதல் 7 வரை ஒரு வரிசையைத் தேர்ந்தெடுங்கள்.', te: 'మీరు పసుపు. 1 నుండి 7 లో ఒక వరుస ఎంచుకోండి.', es: 'Eres el amarillo. Elige una columna, del 1 al 7.', fr: 'Tu es jaune. Choisis une colonne, de 1 à 7.', de: 'Du bist Gelb. Wähle eine Spalte, 1 bis 7.' },
    MINE: { en: 'I drop in {n}. Your turn.', hi: 'मैं {n} में डालता हूँ। आपकी बारी।', gu: 'હું {n} માં નાખું છું. તમારો વારો.', mr: 'मी {n} मध्ये टाकतो. तुमची पाळी.', bn: 'আমি {n} নম্বরে ফেললাম। আপনার পালা।', ta: 'நான் {n} இல் போடுகிறேன். உங்கள் முறை.', te: 'నేను {n} లో వేశాను. మీ వంతు.', es: 'Yo voy a la {n}. Te toca.', fr: 'Je joue la {n}. À toi.', de: 'Ich nehme die {n}. Du bist dran.' },
    FULL: { en: 'That column is full. Pick another.', hi: 'वह कॉलम भर गया है। कोई और चुनिए।', gu: 'એ કૉલમ ભરાઈ ગઈ છે. બીજી પસંદ કરો.', mr: 'तो कॉलम भरला आहे. दुसरा निवडा.', bn: 'ওই কলাম ভরা। অন্যটা নিন।', ta: 'அந்த வரிசை நிரம்பிவிட்டது. வேறு ஒன்று.', te: 'ఆ వరుస నిండిపోయింది. ఇంకోటి ఎంచుకోండి.', es: 'Esa columna está llena. Elige otra.', fr: 'Cette colonne est pleine. Choisis-en une autre.', de: 'Die Spalte ist voll. Nimm eine andere.' },
    deal: function (level, starts) { this.level = level; this.board = Array(W * H).fill(''); this.end = ''; this.won = null; this.last = -1; return starts === 'O' ? this.reply() : { say: [[this.YOURS]], end: '' }; },
    drop: function (col, who) { var i = top(this.board, col); this.board[i] = who; this.last = i; this.won = made(this.board, i) || null; this.end = this.won ? who : this.board.every(Boolean) ? '=' : ''; },
    reply: function () { var col = choose(this.board, this.level); this.drop(col, 'O'); return { say: this.end ? [] : [[this.MINE, { n: col + 1 }]], end: this.end }; },
    put: function (col) { if (top(this.board, col) < 0) return { say: [[this.FULL]], end: '' }; this.drop(col, 'X'); return this.end ? { say: [], end: this.end } : this.reply(); },
    read: function (text) { var n = number(text); return n >= 1 && n <= W ? n - 1 : -1; },
    about: function () {
      var b = this.board, rows = []; for (var k = H - 1; k >= 0; k--) rows.push(ORDER.slice().sort().map(function (c) { return b[c * H + k] || '.'; }).join(''));
      return 'Four in a row. They are X (yellow), you are O (green). The board from the top row down, columns 1 to 7: ' + rows.join(' / ') + '.';
    }
  };

  // ---- stone, paper, scissors
  var HANDS = [{ en: 'stone', hi: 'पत्थर', gu: 'પથ્થર', mr: 'दगड', bn: 'পাথর', ta: 'கல்', te: 'రాయి', es: 'piedra', fr: 'pierre', de: 'Stein' }, { en: 'paper', hi: 'कागज़', gu: 'કાગળ', mr: 'कागद', bn: 'কাগজ', ta: 'காகிதம்', te: 'కాగితం', es: 'papel', fr: 'feuille', de: 'Papier' }, { en: 'scissors', hi: 'कैंची', gu: 'કાતર', mr: 'कात्री', bn: 'কাঁচি', ta: 'கத்தரிக்கோல்', te: 'కత్తెర', es: 'tijera', fr: 'ciseaux', de: 'Schere' }];
  var ALSO = ['rock|stones|rocks|a rock|a stone|पथ्थर|स्टोन|रॉक|સ્ટોન', 'papers|papier|पेपर|कागज|પેપર|a paper', 'scissor|a scissor|caesar|scissors cut|सीज़र|सिजर|कैची|સીઝર|tijeras'].map(function (w) { return w.split('|'); });
  var hands = {
    free: true,   // every round stands by itself: no levels, and nothing to start again
    ASK: { en: 'Stone, paper or scissors?', hi: 'पत्थर, कागज़ या कैंची?', gu: 'પથ્થર, કાગળ કે કાતર?', mr: 'दगड, कागद की कात्री?', bn: 'পাথর, কাগজ না কাঁচি?', ta: 'கல், காகிதம், கத்தரிக்கோல்?', te: 'రాయి, కాగితం, కత్తెర?', es: '¿Piedra, papel o tijera?', fr: 'Pierre, feuille ou ciseaux ?', de: 'Stein, Papier oder Schere?' },
    X: { en: 'I have {h}. You win! Again?', hi: 'मेरा {h}। आप जीते! फिर से?', gu: 'મારું {h}. તમે જીત્યા! ફરીથી?', mr: 'माझा {h}. तुम्ही जिंकलात! पुन्हा?', bn: 'আমার {h}। আপনি জিতলেন! আবার?', ta: 'என்னுடையது {h}. நீங்கள் வென்றீர்கள்! மீண்டும்?', te: 'నాది {h}. మీరు గెలిచారు! మళ్ళీ?', es: 'Yo, {h}. ¡Ganas tú! ¿Otra?', fr: "J'ai {h}. Tu gagnes ! Encore ?", de: 'Ich habe {h}. Du gewinnst! Noch mal?' },
    O: { en: 'I have {h}. I win! Again?', hi: 'मेरा {h}। मैं जीता! फिर से?', gu: 'મારું {h}. હું જીત્યો! ફરીથી?', mr: 'माझा {h}. मी जिंकलो! पुन्हा?', bn: 'আমার {h}। আমি জিতলাম! আবার?', ta: 'என்னுடையது {h}. நான் வென்றேன்! மீண்டும்?', te: 'నాది {h}. నేను గెలిచాను! మళ్ళీ?', es: 'Yo, {h}. ¡Gano yo! ¿Otra?', fr: "J'ai {h}. Je gagne ! Encore ?", de: 'Ich habe {h}. Ich gewinne! Noch mal?' },
    '=': { en: 'I have {h} too. A draw! Again?', hi: 'मेरा भी {h}। बराबर! फिर से?', gu: 'મારું પણ {h}. સરખા! ફરીથી?', mr: 'माझा पण {h}. बरोबरी! पुन्हा?', bn: 'আমারও {h}। সমান! আবার?', ta: 'என்னுடையதும் {h}. சமன்! மீண்டும்?', te: 'నాది కూడా {h}. సమం! మళ్ళీ?', es: 'Yo también, {h}. ¡Empate! ¿Otra?', fr: "J'ai {h} aussi. Égalité ! Encore ?", de: 'Ich habe auch {h}. Gleichstand! Noch mal?' },
    HANDS: HANDS,
    deal: function () { this.yours = this.mine = -1; this.end = ''; return { say: [[this.ASK]], end: '' }; },
    put: function (i) { this.mine = any(3); this.yours = i; this.end = ['=', 'X', 'O'][(i - this.mine + 3) % 3]; return { say: [[this[this.end], { h: HANDS[this.mine] }]], end: this.end, done: true }; },
    read: function (text) {
      var t = plain(text).replace(/^(?:ok |okay |now )?(?:i say |i choose |i take |i have |i go with |i pick |my )?/, '').replace(/ (?:please|this time)$/, '');
      return HANDS.findIndex(function (h, i) { return ALSO[i].indexOf(t) >= 0 || Object.keys(h).some(function (l) { return h[l].toLowerCase() === t; }); });
    },
    about: function () { return 'Stone, paper, scissors. ' + (this.yours < 0 ? 'No round played yet.' : 'Last round: they had ' + HANDS[this.yours].en + ', you had ' + HANDS[this.mine].en + '.') + ' The app picks your hand: never name one yourself.'; }
  };

  // ---- guess my number
  var UP_TO = { easy: [20, 6], normal: [50, 6], hard: [100, 6] };   // the highest number, and how many guesses
  var guess = {
    ASK: { en: "I'm thinking of a number from 1 to {m}. You have {t} guesses.", hi: 'मैंने 1 से {m} तक एक नंबर सोचा है। आपके पास {t} मौके हैं।', gu: 'મેં 1 થી {m} સુધીનો એક નંબર ધાર્યો છે. તમારી પાસે {t} તક છે.', mr: 'मी 1 ते {m} मधला एक नंबर मनात धरला आहे. तुम्हाला {t} संधी आहेत.', bn: 'আমি ১ থেকে {m} এর মধ্যে একটা সংখ্যা ভেবেছি। আপনার {t}টি সুযোগ।', ta: '1 முதல் {m} வரை ஒரு எண்ணை நினைத்திருக்கிறேன். உங்களுக்கு {t} வாய்ப்புகள்.', te: '1 నుండి {m} లో ఒక సంఖ్య అనుకున్నాను. మీకు {t} అవకాశాలు.', es: 'Pienso en un número del 1 al {m}. Tienes {t} intentos.', fr: 'Je pense à un nombre de 1 à {m}. Tu as {t} essais.', de: 'Ich denke an eine Zahl von 1 bis {m}. Du hast {t} Versuche.' },
    UP: { en: 'Higher than {g}! Guesses left: {t}.', hi: '{g} से बड़ा! बचे मौके: {t}।', gu: '{g} થી મોટો! બાકી તક: {t}.', mr: '{g} पेक्षा मोठा! उरलेल्या संधी: {t}.', bn: '{g} এর চেয়ে বড়! বাকি সুযোগ: {t}।', ta: '{g} ஐ விட பெரியது! மீதி வாய்ப்புகள்: {t}.', te: '{g} కంటే పెద్దది! మిగిలిన అవకాశాలు: {t}.', es: '¡Más alto que {g}! Intentos: {t}.', fr: 'Plus grand que {g} ! Essais restants : {t}.', de: 'Höher als {g}! Noch {t} Versuche.' },
    DOWN: { en: 'Lower than {g}! Guesses left: {t}.', hi: '{g} से छोटा! बचे मौके: {t}।', gu: '{g} થી નાનો! બાકી તક: {t}.', mr: '{g} पेक्षा लहान! उरलेल्या संधी: {t}.', bn: '{g} এর চেয়ে ছোট! বাকি সুযোগ: {t}।', ta: '{g} ஐ விட சிறியது! மீதி வாய்ப்புகள்: {t}.', te: '{g} కంటే చిన్నది! మిగిలిన అవకాశాలు: {t}.', es: '¡Más bajo que {g}! Intentos: {t}.', fr: 'Plus petit que {g} ! Essais restants : {t}.', de: 'Niedriger als {g}! Noch {t} Versuche.' },
    RANGE: { en: 'It is between {a} and {b}. Try one of those.', hi: 'वह {a} और {b} के बीच है। उनमें से कहिए।', gu: 'એ {a} અને {b} ની વચ્ચે છે. એમાંથી કહો.', mr: 'तो {a} ते {b} मध्ये आहे. त्यातला सांगा.', bn: 'ওটা {a} থেকে {b} এর মধ্যে। তার একটা বলুন।', ta: 'அது {a} முதல் {b} வரை. அதில் ஒன்று சொல்லுங்கள்.', te: 'అది {a} నుండి {b} మధ్య ఉంది. అందులో ఒకటి చెప్పండి.', es: 'Está entre {a} y {b}. Prueba uno de esos.', fr: 'Il est entre {a} et {b}. Essaie dans cet intervalle.', de: 'Sie liegt zwischen {a} und {b}. Versuch eine davon.' },
    WAS: { en: 'It was {n}.', hi: 'नंबर {n} था।', gu: 'નંબર {n} હતો.', mr: 'नंबर {n} होता.', bn: 'সংখ্যাটা ছিল {n}।', ta: 'அது {n}.', te: 'అది {n}.', es: 'Era el {n}.', fr: "C'était {n}.", de: 'Es war die {n}.' },
    deal: function (level) { var l = UP_TO[level]; this.low = 1; this.high = this.most = l[0]; this.left = l[1]; this.tried = []; this.end = ''; this.secret = 1 + any(l[0]); return { say: [[this.ASK, { m: l[0], t: l[1] }]], end: '' }; },
    put: function (n) {
      if (n < this.low || n > this.high) return { say: [[this.RANGE, { a: this.low, b: this.high }]], end: '' };   // costs nothing
      this.left--; this.tried.push(n);
      if (n === this.secret || !this.left) { this.end = n === this.secret ? 'X' : 'O'; return { say: [[this.WAS, { n: this.secret }]], end: this.end }; }
      var up = n < this.secret; if (up) this.low = n + 1; else this.high = n - 1;
      return { say: [[up ? this.UP : this.DOWN, { g: n, t: this.left }]], end: '' };
    },
    read: number,
    about: function () { return 'Guess my number: you thought of a number from 1 to ' + this.most + (this.end ? ', it was ' + this.secret : '. Only the app knows it, so never hint at it or judge a guess. By their guesses it is from ' + this.low + ' to ' + this.high) + '. Guesses so far: ' + (this.tried.join(', ') || 'none') + '. Guesses left: ' + this.left + '.'; }
  };
  // ---- snakes and ladders: 36 squares, so that a round stays short. Reaching or passing the last one wins
  var JUMPS = { 2: 14, 4: 16, 10: 27, 21: 33, 18: 5, 24: 12, 29: 17, 35: 23 }, LAST = 36;
  var ROLL = new Set(('roll|roll it|roll again|roll the dice|roll the die|roll dice|throw|throw it|throw the dice|dice|the dice|go|go on|my turn|next|your turn|ok roll|okay roll|i roll|role|role the dice|' +
    'पासा|पासा फेंको|पासा फेंकिए|पासा फेंकता हूँ|पासा फेंकती हूँ|फेंको|चलो|रोल|रोल करो|પાસો|પાસો ફેંકો|પાસા ફેંકો|ફેંકો|ચાલો|રોલ|રોલ કરો|फासा|फासा टाक|फासा टाका|टाक|पासा टाक|ছক্কা|ছক্কা মারো|গুটি ফেলো|চালো|রোল|' +
    'பகடை|பகடை உருட்டு|உருட்டு|ரோல்|పాచిక|పాచిక వెయ్యి|పాచికలు వెయ్యి|వెయ్యి|రోల్|tira|tirar|tira el dado|lanza|lanza el dado|dado|lance|lance le dé|je lance|dé|würfeln|würfel|würfle|ich würfle').split('|'));
  var snakes = {
    luck: true,   // only dice: no levels
    ASK: { en: 'First to square {m} wins. Say roll!', hi: 'जो पहले {m} पर पहुँचे, वह जीता। रोल बोलिए!', gu: 'જે પહેલાં {m} પર પહોંચે તે જીતે. રોલ બોલો!', mr: 'जो आधी {m} वर पोहोचेल तो जिंकेल. रोल म्हणा!', bn: 'যে আগে {m} নম্বরে পৌঁছাবে সে জিতবে। রোল বলুন!', ta: 'முதலில் {m} ஐ அடைபவர் வெற்றி. ரோல் சொல்லுங்கள்!', te: 'ముందు {m} చేరినవారు గెలుస్తారు. రోల్ అనండి!', es: 'Gana quien llegue antes a la {m}. ¡Di tira!', fr: 'Le premier à la case {m} gagne. Dis lance !', de: 'Wer zuerst auf Feld {m} ist, gewinnt. Sag würfeln!' },
    X: { en: 'You roll {d}:', hi: 'आपका पासा {d}:', gu: 'તમારો પાસો {d}:', mr: 'तुमचा फासा {d}:', bn: 'আপনার ছক্কা {d}:', ta: 'உங்கள் பகடை {d}:', te: 'మీ పాచిక {d}:', es: 'Tú sacas {d}:', fr: 'Tu fais {d} :', de: 'Du würfelst {d}:' },
    O: { en: 'I roll {d}:', hi: 'मेरा पासा {d}:', gu: 'મારો પાસો {d}:', mr: 'माझा फासा {d}:', bn: 'আমার ছক্কা {d}:', ta: 'என் பகடை {d}:', te: 'నా పాచిక {d}:', es: 'Yo saco {d}:', fr: 'Je fais {d} :', de: 'Ich würfle {d}:' },
    TO: { en: 'square {n}.', hi: '{n} पर।', gu: '{n} પર.', mr: '{n} वर.', bn: '{n} নম্বরে।', ta: '{n} க்கு.', te: '{n} కి.', es: 'casilla {n}.', fr: 'case {n}.', de: 'Feld {n}.' },
    UP: { en: 'up a ladder to {n}!', hi: 'सीढ़ी चढ़कर {n} पर!', gu: 'સીડી ચડીને {n} પર!', mr: 'शिडी चढून {n} वर!', bn: 'মই বেয়ে {n} নম্বরে!', ta: 'ஏணியில் ஏறி {n} க்கு!', te: 'నిచ్చెన ఎక్కి {n} కి!', es: '¡sube la escalera a la {n}!', fr: "l'échelle monte à la case {n} !", de: 'die Leiter hoch auf {n}!' },
    DOWN: { en: 'oh no, a snake! Down to {n}.', hi: 'अरे, साँप! नीचे {n} पर।', gu: 'અરે, સાપ! નીચે {n} પર.', mr: 'अरेरे, साप! खाली {n} वर.', bn: 'ইশ, সাপ! নেমে {n} নম্বরে।', ta: 'ஐயோ, பாம்பு! கீழே {n} க்கு.', te: 'అయ్యో, పాము! కిందకు {n} కి.', es: '¡ay, una serpiente! Baja a la {n}.', fr: 'aïe, un serpent ! Retour à la case {n}.', de: 'oh nein, eine Schlange! Runter auf {n}.' },
    NEXT: { en: 'Your roll!', hi: 'आपकी बारी!', gu: 'તમારો વારો!', mr: 'तुमची पाळी!', bn: 'আপনার পালা!', ta: 'உங்கள் முறை!', te: 'మీ వంతు!', es: '¡Te toca!', fr: 'À toi !', de: 'Du bist dran!' },
    JUMPS: JUMPS, LAST: LAST,
    deal: function (level, starts) {
      this.at = { X: 0, O: 0 }; this.dice = { X: 0, O: 0 }; this.end = '';
      var say = [[this.ASK, { m: LAST }]]; if (starts === 'O') say = this.roll('O').concat([[this.NEXT]]);
      return { say: say, end: '' };
    },
    roll: function (who) {   // one throw, and what to say about it
      var d = 1 + any(6), on = Math.min(LAST, this.at[who] + d), n = JUMPS[on] || on;
      this.dice[who] = d; this.at[who] = n; if (n === LAST) this.end = who;
      return [[this[who], { d: d }], [n > on ? this.UP : n < on ? this.DOWN : this.TO, { n: n }]];
    },
    put: function () {
      var say = this.roll('X'); if (!this.end) say = say.concat(this.roll('O')); if (!this.end) say.push([this.NEXT]);
      return { say: say, end: this.end };
    },
    read: function (text) { return ROLL.has(plain(text).replace(/ please$/, '')) ? 0 : -1; },
    about: function () {
      return 'Snakes and ladders, first to square ' + LAST + ', pure luck. They are on ' + this.at.X + ', you are on ' + this.at.O + ' (0 is the start).' + (this.dice.X ? ' They last rolled ' + this.dice.X + '.' : '') + (this.dice.O ? ' You last rolled ' + this.dice.O + '.' : '') +
        (this.end ? this.end === 'X' ? ' They won.' : ' You won.' : ' They roll next, by saying roll.') + ' The app rolls for both: never name a roll or a square yourself.';
    }
  };
  window.Games = { four: four, hands: hands, number: guess, snakes: snakes, column: top, cells: H };
})();
