/* X and O. They are X, the assistant is O. The rules, its moves and the words for the squares are here, so a move needs no AI.
   Squares are numbered 1 to 9 from the top left. Nothing here touches the page; screens.js draws it. */
(function () {
  var LINES = [[0, 1, 2], [3, 4, 5], [6, 7, 8], [0, 3, 6], [1, 4, 7], [2, 5, 8], [0, 4, 8], [2, 4, 6]];
  var SLIPS = { easy: 0.7, normal: 0.25, hard: 0 };   // how often it doesn't look for the best move, so that they can win
  var known = {};   // positions it has thought through
  function line(b) { return LINES.find(function (l) { return b[l[0]] && b[l[0]] === b[l[1]] && b[l[0]] === b[l[2]]; }) || null; }
  function free(b) { return b.map(function (x, i) { return x ? -1 : i; }).filter(function (i) { return i >= 0; }); }
  function over(b) { var l = line(b); return l ? b[l[0]] : free(b).length ? '' : '='; }
  function worth(b, who, deep) {   // for O: the best that can still come of it
    var key = b.map(function (x) { return x || '-'; }).join('') + who + deep; if (key in known) return known[key];
    return known[key] = look(b, who, deep);
  }
  function look(b, who, deep) {
    var end = over(b); if (end) return end === 'O' ? 10 - deep : end === 'X' ? deep - 10 : 0;
    var all = free(b).map(function (i) { b[i] = who; var w = worth(b, who === 'O' ? 'X' : 'O', deep + 1); b[i] = ''; return w; });
    return Math[who === 'O' ? 'max' : 'min'].apply(null, all);
  }
  function choose(board, level, random) {
    var b = board.slice(), left = free(b), chance = random || Math.random;
    if (chance() < (level in SLIPS ? SLIPS[level] : SLIPS.normal)) return left[Math.floor(chance() * left.length)];
    var scores = left.map(function (i) { b[i] = 'O'; var w = worth(b, 'X', 1); b[i] = ''; return w; }), most = Math.max.apply(null, scores);
    var best = left.filter(function (x, n) { return scores[n] === most; });
    return best[Math.floor(chance() * best.length)];
  }
  var NAMES = ['1|one|top left|left top|upper left|एक|ऊपर बाएं|ऊपर बाएँ|એક|ઉપર ડાબે', '2|two|to|too|top|top middle|top centre|top center|दो|ऊपर|ऊपर बीच में|બે|ઉપર|दोन|वर', '3|three|top right|right top|upper right|तीन|ऊपर दाएं|ऊपर दाएँ|ત્રણ|ઉપર જમણે',
    '4|four|for|left|middle left|left middle|चार|बाएं|बाएँ|ચાર|ડાબે|डावीकडे', '5|five|centre|center|middle|the middle|the centre|the center|in the middle|पांच|पाँच|बीच|बीच में|બીચમાં|પાંચ|વચ્ચે|पाच|मध्ये|centro|au milieu|mitte', '6|six|right|middle right|right middle|छह|छः|छे|दाएं|दाएँ|છ|જમણે|सहा|उजवीकडे',
    '7|seven|bottom left|left bottom|lower left|सात|नीचे बाएं|नीचे बाएँ|સાત|નીચે ડાબે', '8|eight|ate|bottom|bottom middle|bottom centre|bottom center|आठ|नीचे|नीचे बीच में|આઠ|નીચે|खाली', '9|nine|bottom right|right bottom|lower right|नौ|नीचे दाएं|नीचे दाएँ|નવ|નીચે જમણે|नऊ'];
  var DIGITS = ['०१२३४५६७८९', '૦૧૨૩૪૫૬૭૮૯', '০১২৩৪৫৬৭৮৯', '௦௧௨௩௪௫௬௭௮௯', '౦౧౨౩౪౫౬౭౮౯'];
  function square(text) {   // 0 to 8, or -1 when the words aren't a square
    var said = text.toLowerCase().replace(/[.,!?।-]/g, ' ').replace(/\s+/g, ' ').trim().replace(/^(?:ok |okay |now )?(?:i take|i'll take|i'll go|i choose|i want|i go|my move is|put it|put x|put mine|x|go|play|take) /, '')
      .replace(/^(?:in|on|at|into|to) (?=.)/, '').replace(/^the /, '').replace(/^(?:number|square|box) /, '').replace(/^the /, '').replace(/ please$/, '').replace(/ (?:square|corner|one|box|में|પર|માં|वाला)$/, '');
    DIGITS.forEach(function (d) { said = said.replace(/./gu, function (c) { var i = d.indexOf(c); return i < 0 ? c : String(i); }); });
    return NAMES.findIndex(function (n) { return n.split('|').indexOf(said) >= 0; });
  }
  window.Game = { line: line, over: over, choose: choose, square: square };
})();
