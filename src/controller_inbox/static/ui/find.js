/* "Find in this file": the sections that hold what was typed, as documents.find_in_parts finds them for the classic
   file page (the two are tested against each other). */

const escape = (word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
// Letters whose mark isn't a separate accent, and the quotation marks and dashes Word types by itself.
const TYPED_AS = { ł: "l", Ł: "L", ø: "o", Ø: "O", đ: "d", Đ: "D", ħ: "h", Ħ: "H", ı: "i", "’": "'", "‘": "'", ʼ: "'", "“": '"', "”": '"', "–": "-", "—": "-", "‑": "-" };
const AMOUNT = /^[-(]?(?:US\$|[$€£])?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\)?$/i;

/** Text as a find compares it: "Muller" finds "Müller" and "O'Brien" finds "O’Brien". A letter for a letter, so what is
    found is marked in the text as it is. */
function plain(text) {
  return text.replace(/[^\x00-\x7f]/g, (letter) => {
    if (TYPED_AS[letter]) return TYPED_AS[letter];
    const base = /\p{L}/u.test(letter) ? letter.normalize("NFKD").replace(/\p{M}/gu, "") : "";
    return base.length === 1 ? base : letter;
  });
}

/** ``text`` in pieces, each with whether it is one to mark. */
export function piecesFound(text, pattern) {
  const pieces = [];
  let at = 0;
  for (const match of plain(text).matchAll(pattern)) {
    const end = match.index + match[0].length;
    pieces.push([text.slice(at, match.index), false], [text.slice(match.index, end), true]);
    at = end;
  }
  return [...pieces, [text.slice(at), false]].filter(([piece]) => piece);
}

/** A word as a pattern. An amount is found however it is written: 12850, 12,850 and $12,850.00 are one; typed without
    cents, with any cents. Figures alone may also be part of a longer number (an invoice's). */
function wordPattern(word) {
  const amount = word.match(AMOUNT);
  if (!amount) return escape(word);
  const whole = amount[1].replace(/,/g, "");
  const grouped = whole.replace(/\B(?=(\d{3})+$)/g, "[,.'\u00a0\u202f]?");
  const cents = amount[2] === undefined ? "(?:[.,]\\d{1,2})?" : /^0+$/.test(amount[2]) ? "(?:[.,]00?)?" : `[.,]${amount[2].replace(/0$/, "")}0?`;
  const written = `(?<!\\d)(?<!\\d[.,])${grouped}${cents}(?!\\d)(?![.,]\\d)`;
  return word === whole ? `(?:${written}|${escape(word)})` : written;
}

/** ``{ hits, whole, pattern }``: the sections (their numbers in ``parts``) that hold ``typed`` as it is or, when none
    does (``whole`` false), every word of it; and the pattern of what to mark in them. */
export function findInParts(parts, typed) {
  const words = plain(typed).split(/\s+/).filter(Boolean);
  if (!words.length) return { hits: [], whole: true, pattern: null };
  const patterns = words.map(wordPattern);
  // The heading of a section counts too ("page 3", a sheet's name), but figures alone aren't its cell range.
  const named = /\p{L}/u.test(typed);
  const texts = parts.map((part) => [plain(part.text), named ? plain(part.label || "") : ""]);
  const having = (tests) => texts.flatMap(([text, label], i) => (tests.every((test) => test.test(text) || test.test(label)) ? [i] : []));
  const phrase = patterns.join("[\\s|]+");
  const hits = having([new RegExp(phrase, "i")]);
  if (hits.length || words.length === 1) return { hits, whole: true, pattern: new RegExp(phrase, "gi") };
  return { hits: having(patterns.map((one) => new RegExp(one, "i"))), whole: false, pattern: new RegExp(patterns.join("|"), "gi") };
}
