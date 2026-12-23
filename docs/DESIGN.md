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
- Everything works at the larger text sizes, in a small window, and by keyboard alone, with the focus always visible.

**Behaviour**

- What a person typed is never lost: not by a reload, a second window or an update.
- What is under way is said, with what it is doing. A button that was pressed shows it.
- An action can be undone where it was made; what can't be, asks first. Not there yet: **Clear notes**, a file taken out
  of a conversation, and **Remove my table** do neither.
- The page doesn't move under the pointer, and the keys stay where they were after an action.

**Words**

- Plain words, the ones the person would use: "Held as possible payment fraud: verify by phone", not "risk score 82".
- Say what happened, then what to do. An error never shows a code or a file name alone.
- Short sentences and sentence case. No jokes, no exclamation marks, no apologies.
- Never sound surer than the mail. "Says it is due", not "is due", when only one sentence said so.

**Building it**

- Plain JavaScript and CSS, with no build step and nothing fetched from the internet: no web fonts, no outside scripts.
- What one view shows as a fact, the other shows with the same words and the same figure.
