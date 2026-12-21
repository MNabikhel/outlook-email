/* "Find in this file": the sections that hold what was typed, as documents.find_in_parts finds them for the classic
   file page (the two are tested against each other). */

const escape = (word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const AMOUNT = /^[-(]?(?:US\$|[$€£])?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\)?$/i;

/** A word as a pattern. An amount is found however it is written: 12850, 12,850 and $12,850.00 are one; typed without
    cents, with any cents. Figures alone may also be part of a longer number (an invoice's). */
function wordPattern(word) {
  const amount = word.match(AMOUNT);
  if (!amount) return escape(word);
  const whole = amount[1].replace(/,/g, "");
  const grouped = whole.replace(/\B(?=(\d{3})+$)/g, "[,.'’\u00a0\u202f]?");
  const cents = amount[2] === undefined ? "(?:[.,]\\d{1,2})?" : /^0+$/.test(amount[2]) ? "(?:[.,]00?)?" : `[.,]${amount[2].replace(/0$/, "")}0?`;
  const written = `(?<!\\d)(?<!\\d[.,])${grouped}${cents}(?!\\d)(?![.,]\\d)`;
  return word === whole ? `(?:${written}|${escape(word)})` : written;
}

/** ``{ hits, whole, pattern }``: the sections (their numbers in ``parts``) that hold ``typed`` as it is or, when none
    does (``whole`` false), every word of it; and the pattern of what to mark in them. */
export function findInParts(parts, typed) {
  const words = typed.split(/\s+/).filter(Boolean);
  if (!words.length) return { hits: [], whole: true, pattern: null };
  const patterns = words.map(wordPattern);
  // The heading of a section counts too ("page 3", a sheet's name), but figures alone aren't its cell range.
  const named = /\p{L}/u.test(typed);
  const having = (tests) => parts.flatMap((part, i) => (tests.every((test) => test.test(part.text) || (named && test.test(part.label))) ? [i] : []));
  const phrase = patterns.join("[\\s|]+");
  const hits = having([new RegExp(phrase, "i")]);
  if (hits.length || words.length === 1) return { hits, whole: true, pattern: new RegExp(`(${phrase})`, "gi") };
  return { hits: having(patterns.map((one) => new RegExp(one, "i"))), whole: false, pattern: new RegExp(`(${patterns.join("|")})`, "gi") };
}
