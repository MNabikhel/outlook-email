"""Puts the proposed fixes of found/timing.md into a COPY of the code (tmpdata/try), to see that they work. The repo is not touched."""
import shutil
from pathlib import Path

T = Path(__file__).resolve().parent
TRY = T.parent / "tmpdata" / "try"
shutil.copytree("src", TRY / "src", dirs_exist_ok=True)
APP = TRY / "src/controller_inbox"

def fix(path, *pairs):
    text = (APP / path).read_text()
    for old, new in pairs:
        assert text.count(old) == 1, (path, old, text.count(old))
        text = text.replace(old, new)
    (APP / path).write_text(text)

fix(
    "static/ui/main.js",
    # Done far down a list with no row chosen: the list stays where it is
    ("  if (item.leaving || item.busy) return;\n  if (needsReview(item)) return navigate(mailUrl(item.emailId));",
     "  if (item.leaving || item.busy) return;\n  S.sel ||= item.key;\n  if (needsReview(item)) {\n    S.focus = { emailId: item.emailId, at: \"fraud\" };\n    return navigate(mailUrl(item.emailId));\n  }"),
    # an email found from the search: the keys are on it, not on the search button
    ("  openMail: (id) => navigate(mailUrl(id)),", "  openMail: (id) => {\n    S.focus = { emailId: id, at: \"heading\" };\n    navigate(mailUrl(id));\n  },"),
    ("  if (command && COMMANDS[command.dataset.cmd]) {\n    event.preventDefault();\n    return", "  if (command && COMMANDS[command.dataset.cmd]) {\n    event.preventDefault();\n    return event.detail > 1 ? undefined :"),
)
fix("static/ui/palette.js", ("if (event.target === overlay) hide();", "if (event.target === overlay && event.detail < 2) hide();"))
fix(
    "templates/base.html",
    ("      var sent = null, until = Infinity;", "      var sent = null, until = Infinity, first = null;"),
    ("        if (again || (sends && event.detail > 1))",
     "        var on = event.target.closest && event.target.closest('a, button, summary');\n        if (event.detail < 2) first = on;\n        if (again || (event.detail > 1 && (sends || on !== first)))"),
)
fix(
    "static/app.js",
    ("  document.addEventListener(\"click\", (event) => closeMenus(",
     "  document.addEventListener(\"toggle\", (event) => {\n    const pop = event.target.matches?.(\"details.later[open]\") && $(\".later-pop\", event.target);\n    if (pop && pop.getBoundingClientRect().bottom > innerHeight) Object.assign(pop.style, { top: \"auto\", bottom: \"calc(100% + 4px)\" });\n  }, true);\n  document.addEventListener(\"click\", (event) => closeMenus("),
)
print(TRY)
