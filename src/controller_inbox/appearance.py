"""How the pages look: how large the text is, the colors for color blindness, and the importance written on each email in the lists (the
workspace's lists and digest, and Today and the digest on the classic pages, whose Inbox shows it in a column either
way; a held email says Held for fraud). Settings → Appearance in the workspace, Setup → Text size and Colors on the
classic pages.

All are saved for CloseDesk on this computer (in the database, with the other Setup choices), not in one browser, so
the workspace and the classic pages use them alike. The server writes them onto each page's <html> as it sends it, so
a page never paints in the other colors first; the stylesheets do the rest."""

from __future__ import annotations

from markupsafe import Markup

from controller_inbox.store import Store

COLORS = ("standard", "color-blind")
TEXT_SIZES = {"normal": "Normal", "large": "Large", "larger": "Larger"}
# Their keys in sync_state (store.SETTING_KEYS keeps them when the sample mailbox is loaded).
COLORS_KEY = "colors"
WORDS_KEY = "importance_words"
SIZE_KEY = "text_size"


def current(store: Store) -> dict:
    """{"colors": "standard" or "color-blind", "importance_words": True or False}. A value saved by something else (or
    by a later version) is the standard colors, and no words. With "text_size" when that isn't Normal."""
    colors, size = store.get_state(COLORS_KEY), store.get_state(SIZE_KEY)
    look = {"colors": colors if colors in COLORS else "standard", "importance_words": store.get_state(WORDS_KEY) == "1"}
    return look | ({"text_size": size} if size in TEXT_SIZES and size != "normal" else {})


def save(store: Store, *, colors: str | None = None, importance_words: bool | None = None, text_size: str | None = None) -> dict:
    """Save what is given (None leaves that one as it is) and say what is in use now. ValueError for colors that
    aren't one of COLORS, or a size that isn't one of TEXT_SIZES."""
    if colors is not None and colors not in COLORS:
        raise ValueError(f"Unknown colors: {colors!r}")
    if text_size is not None and text_size not in TEXT_SIZES:
        raise ValueError(f"Unknown text size: {text_size!r}")
    if text_size is not None:
        store.set_state(SIZE_KEY, text_size)
    if colors is not None:
        store.set_state(COLORS_KEY, colors)
    if importance_words is not None:
        store.set_state(WORDS_KEY, "1" if importance_words else "0")
    return current(store)


def on_saved_page(html: str, look: dict | None) -> str:
    """A page saved as it was written (the printable digest), with this look on its <html> as CloseDesk shows it."""
    return html.replace('<html lang="en">', f'<html lang="en"{html_attrs(look)}>', 1)


def html_attrs(look: dict | None) -> Markup:
    """What goes on <html> for this look, after lang="en": ' data-colors="color-blind"', ' data-importance-words="on"' and
    ' data-text-size="large"' when chosen; nothing otherwise, and nothing for a page rendered without a look."""
    if not look:
        return Markup("")
    attrs = ""
    if look.get("colors") == "color-blind":
        attrs += ' data-colors="color-blind"'
    if look.get("importance_words"):
        attrs += ' data-importance-words="on"'
    if look.get("text_size") in TEXT_SIZES and look["text_size"] != "normal":
        attrs += f' data-text-size="{look["text_size"]}"'
    return Markup(attrs)
