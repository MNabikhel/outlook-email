/* "Copy" under an answer of Ask CloseDesk, in the workspace and the classic chat: the answer in plain text, as it is
   pasted into an email or Word. */

/** What an answer looked up without a model starts with: about CloseDesk, not part of what is passed on. */
const LOOKED_UP = /^(?:The local model isn't running, so this is a straight lookup\.|Here's a straight lookup instead\.)[ \n]*/;
const PIPE_ROW = /^\s*\|(.*)\|\s*$/;
const PIPE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

/** One line without its marks: bold, italics, code (as format.js draws them), and [1] with the space or comma before
 * it. "Invoice [1].pdf" is a file's name and stays. */
function plainLine(line) {
  return line
    .replace(/(?:,?[ \t]*\[\d{1,2}(?:,\s*\d{1,2})*\])+(?![\w(]|\.\w)/g, "")
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/(^|[\s(])\*(?!\s)([^*\n]+?)\*(?=[\s).,!?:;]|$)/g, "$1$2")
    .replace(/`([^`\n]+)`/g, "$1")
    .trimEnd();
}

/** The answer ``text`` with no marks: a list keeps its lines and dashes, a table becomes lines with tabs between its
 * cells. ``warning``: what stands above the answer ("held as possible payment fraud…") goes along, first. */
export function plainAnswer(text, warning = "") {
  const lines = [];
  for (const line of String(text || "").replace(LOOKED_UP, "").split("\n")) {
    const row = line.match(PIPE_ROW);
    if (row && PIPE_RULE.test(line)) continue;
    if (row) lines.push(row[1].split("|").map((cell) => plainLine(cell.trim())).join("\t"));
    else lines.push(plainLine(line.replace(/^\s*#{1,4}\s+/, "").replace(/^(\s*)[*•]\s+/, "$1- ")));
  }
  const plain = lines.join("\n").replace(/\n{3,}/g, "\n\n").trim();
  return [warning && plainLine(warning), plain].filter(Boolean).join("\n\n");
}

/** Put ``text`` on the clipboard; false when the browser won't. Where it asks for a permission it doesn't have, by
 * the older way: from a field out of sight, after which the keys and the words picked out are where they were. */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (error) {
    const at = document.activeElement;
    const field = document.createElement("textarea");
    field.value = text;
    field.setAttribute("aria-hidden", "true");
    field.style.cssText = "position:fixed;top:0;left:-9999px";
    // Beside the button: the page under a preview or the chat may be out of the keyboard's reach.
    (at?.parentElement || document.body).append(field);
    field.select();
    let done = false;
    try {
      done = document.execCommand("copy");
    } catch (failed) {
      done = false;
    }
    field.remove();
    at?.focus?.({ preventScroll: true });
    return done;
  }
}
