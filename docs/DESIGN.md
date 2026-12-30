# Design principles

How CloseDesk looks and speaks. The values themselves live in the two stylesheets: `static/ui/app.css` (the workspace)
and `static/app.css` (the classic pages).

**Looks**

- Calm and dense: a list to work down, not a dashboard to admire. White space separates; boxes are for what matters.
- Colours that carry a meaning come from the tokens at the top of each stylesheet; put new ones there too. The workspace
  has light and dark, set together; the classic pages are light. `tests/test_palette.py` checks contrast and that the
  colours stay apart, also for colour-blind eyes.
- **Red means stop:** critical, held as possible payment fraud, overdue, an error, a button that deletes. **Amber means
  look:** high importance, due soon, a check to make, a figure that differs. Neither is used as decoration.
- Colour never carries the meaning alone: a word or a shape says it too.
- Figures line up (tabular numerals), with their currency when there is more than one.
- A list or page with nothing on it, or that couldn't load: an icon, what is so in bold, what to do, a button if one helps
  (`dom.js` `stateSaid`). Words are never made quiet by fading them; `--muted` and `--faint` are readable everywhere.
- One order on every page: what needs the person first (a payment warning before anything), then the figures and the work,
  then what explains it, quieter and further down. A sentence stands on a page once.
- Quiet facts are plain text with " · " between them. A filled label is for what must be looked at: fraud, caution, a day
  that is near. One filled button to a group.
- A card's heading is sentence case, the same size everywhere. The edge of a row says its importance; on Bills to pay it
  says its day: red overdue or held, amber this week, none after that.
- On paper: black on white in either theme, no buttons, no row cut in two.
- Movement is short (under a fifth of a second), shows what changed, and is off for people who ask for less of it.
- Everything works at the larger text sizes, in a small window, and by keyboard alone, with the focus always visible.

**Behaviour**

- What a person typed is never lost: not by a reload, a second window or an update.
- What is under way is said, with what it is doing. A button that was pressed shows it.
- An action can be undone where it was made; what can't be, asks first. A button that takes away a person's work has an
  **Undo** (notes, a file in a conversation, a fix on a page, a name on Fraud check, an unsaved month-end note), kept
  only while CloseDesk or the page is open. Taking a correction back and deleting a conversation ask first. An Undo that
  trusts someone again asks what adding them asks. Not there yet: **Cancel** on a month-end note drops what was typed.
- The page doesn't move under the pointer, and the keys stay where they were after an action.

**Words**

- Plain words, the ones the person would use: "Held as possible payment fraud: verify by phone", not "risk score 82".
- Say what happened, then what to do. An error never shows a code or a file name alone.
- Short sentences and sentence case. No jokes, no exclamation marks, no apologies.
- Never sound surer than the mail. "Says it is due", not "is due", when only one sentence said so.

**Building it**

- Plain JavaScript and CSS, with no build step and nothing fetched from the internet: no web fonts, no outside scripts.
- What one view shows as a fact, the other shows with the same words and the same figure.
