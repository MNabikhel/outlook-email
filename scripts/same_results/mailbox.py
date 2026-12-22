"""A made-up mailbox of N varied emails with files, as .eml files. mailbox.py OUT N [SEED] [SCANS]"""
import io, json, random, re, sys, zipfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from controller_inbox.demo import make_pdf
import pdffactory as pf

NOW = datetime(2026, 12, 22, 15, 15, tzinfo=timezone.utc)
SAMPLES = [m for n in range(1, 7) for m in json.loads((ROOT / f"scripts/look_mail/writer_{n}.json").read_text())]
FIRST = "Amber Beacon Cedar Delta Echo Falcon Granite Harbor Ivory Juniper Keystone Lantern Maple Northfield Orchard Pioneer Quarry Ridge Summit Timber Union Valley Willow Yellowstone Zephyr".split()
SECOND = "Electric Plumbing Supply Concrete Roofing Glass Steel Paving Lumber Mechanical Drywall Rentals Freight Painting Insulation Surveying".split()
PEOPLE = "Ana Ruiz,Ben Cole,Carla Voss,Dev Patel,Ella Stone,Frank Moy,Gina Hale,Hugo Lind,Iris Wade,Jon Pike,Kay Frost,Leo Marsh,Mia Dunn,Ned Orr,Olga Reyes".split(",")
OURS = "ridgelinebuild.example"

def money(r, top=60000): return f"{r.randint(80, top):,}.{r.randint(0, 99):02d}"
def day(r, a=-40, b=45): return (NOW + timedelta(days=r.randint(a, b))).strftime(r.choice(["%m/%d/%Y", "%B %d, %Y", "%b %d, %Y"]))

def wide_pdf(r, title, heads, rows, foot):
    pages, left = [], list(rows)
    xs = [50 + i * (500 // len(heads)) for i in range(len(heads))]
    while True:
        part, left = left[:34], left[34:]
        items = [pf.Text(50, 740, title, 13)] + pf.sheet_rows([(x, "left") for x in xs], [heads, *part], top=700)
        if not left:
            items += [pf.Text(50, 160 - 14 * i, line, 10) for i, line in enumerate(foot)]
        pages.append(items)
        if not left: break
    return pf.build_pdf(pages)

def xlsx(rows, sheet="Sheet1"):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = sheet
    for row in rows: ws.append(row)
    b = io.BytesIO(); wb.save(b); return b.getvalue()

def docx(lines):
    from docx import Document
    d = Document()
    for l in lines: d.add_paragraph(l)
    t = d.add_table(rows=0, cols=2)
    for l in lines[:3]:
        c = t.add_row().cells; c[0].text = l[:20]; c[1].text = l[-20:]
    b = io.BytesIO(); d.save(b); return b.getvalue()

def scan(lines):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("L", (1275, 1650), 255); d = ImageDraw.Draw(im)
    f = ImageFont.load_default(26)
    for i, l in enumerate(lines[:45]): d.text((110, 110 + 38 * i), l, 0, font=f)
    b = io.BytesIO(); im.save(b, "PDF", resolution=150); return b.getvalue()

def jumble(r, texts):
    """The same digits changed the same way in all of them (years kept)."""
    swap = {}
    def one(m):
        s = m.group()
        if re.fullmatch(r"20\d\d|\d{1,2}|0+", s): return s
        return swap.setdefault(s, str(r.randint(1, 9)) + "".join(r.choice("0123456789") for _ in s[1:]))
    return [re.sub(r"\d+", one, t) for t in texts]

def sample(r):
    m = r.choice(SAMPLES)
    subject, body, text = jumble(r, [m["subject"], m["body"], m["attachment_text"]])
    name = jumble(r, [m["attachment_name"]])[0]
    files = []
    if name:
        lines = text.splitlines() or [subject]
        kind = r.random()
        if kind < .72: data, name = make_pdf([[re.split(r" {3,}", l) if "   " in l else l for l in lines[k:k + 42]] for k in range(0, len(lines), 42)]), re.sub(r"\.\w+$", ".pdf", name)
        elif kind < .84: data, name = xlsx([re.split(r" {2,}", l) for l in lines]), re.sub(r"\.\w+$", ".xlsx", name)
        elif kind < .92: data, name = docx(lines), re.sub(r"\.\w+$", ".docx", name)
        elif kind < .96: data, name = text.encode(), re.sub(r"\.\w+$", ".txt", name)
        else:
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as z: z.writestr(zipfile.ZipInfo("inner.pdf"), make_pdf([lines[:42]]))
            data, name = b.getvalue(), re.sub(r"\.\w+$", ".zip", name)
        files.append((name, data))
    return subject, m["from_name"], m["from_email"], body, files

def vendor(r):
    n = f"{r.choice(FIRST)} {r.choice(SECOND)}"
    return n, re.sub(r"\W", "", n.lower()) + ".example"

def invoice(r):
    n, d = vendor(r); no = f"{r.choice(['INV-', '', 'A', '2026-'])}{r.randint(1000, 99999)}"
    lines = [[str(i + 1), f"{r.choice(SECOND)} work phase {i}", str(r.randint(1, 40)), money(r, 900), money(r, 9000)] for i in range(r.choice([3, 6, 12, 30, 70]))]
    total, due = money(r), day(r, -20, 40)
    pdf = wide_pdf(r, f"{n}  INVOICE {no}", ["Line", "Description", "Qty", "Rate", "Amount"], lines,
                   [f"Invoice number: {no}", f"Invoice date: {day(r, -30, 0)}", f"Subtotal {total}", f"Total due ${total}", f"Due date {due}", f"Bill to: Ridgeline Build LLC   PO {r.randint(1000, 9999)}", f"Remit to {n}"])
    return f"Invoice {no} from {n}", f"{n} Billing", f"billing@{d}", f"Hello,\n\nInvoice {no} for ${total} is attached. It is due {due}.\n\nThank you,\n{n}\n(555) 010-{r.randint(1000, 9999)}", [(f"Invoice_{no}.pdf", pdf)]

def statement(r):
    n, d = vendor(r)
    rows = [[f"{r.randint(1000, 99999)}", day(r, -90, 0), money(r, 8000), money(r, 8000)] for _ in range(r.choice([5, 15, 40, 100]))]
    if r.random() < .5: f = ("Statement.pdf", wide_pdf(r, f"{n}  STATEMENT OF ACCOUNT", ["Invoice", "Date", "Amount", "Balance"], rows, [f"Total balance ${money(r)}"]))
    else: f = ("Statement.xlsx", xlsx([["Invoice", "Date", "Amount", "Balance"], *rows], "Statement"))
    return f"Statement of account - {n}", f"{n} AR", f"ar@{d}", "Hi,\n\nPlease see your monthly statement attached. Several invoices are past due, please let us know when payment will be sent.\n\nRegards", [f]

def scam(r):
    n, d = vendor(r); p = r.choice(PEOPLE)
    return r.choice([
        ("Updated bank details", n, f"billing@{d.replace('e', '3', 1)}", f"Dear customer,\n\nOur bank account has changed. Please send all future payments to account {r.randint(10**8, 10**9)} routing {r.randint(10**8, 10**9 - 1)}. This is urgent, please confirm today and do not call as we are in meetings.\n\n{n}", []),
        ("Quick favor", p, f"{p.split()[0].lower()}.ceo@gmail.com", "Are you at your desk? I need you to buy six gift cards for a client and send me the codes. Keep this between us.\n\nSent from my iPhone", []),
        (f"Wire today - {money(r)}", p, f"{p.replace(' ', '.').lower()}@{OURS}", f"Please wire ${money(r)} to the new account before 3pm. I am boarding a flight.\n\n{p}", []),
    ])

def talk(r):
    p, q = r.choice(PEOPLE), r.choice(PEOPLE); n, _ = vendor(r)
    s, b = r.choice([
        (f"OK to pay {n}?", f"Can you approve {n} invoice {r.randint(1000, 99999)} for ${money(r)}? They want it by {day(r, 0, 12)}."),
        (f"Hold {n}", f"Please hold the {n} payment until the lien waiver is in. I'll tell you when it's fine to release."),
        ("Lunch Thursday", "Tacos or that new noodle place? No rush."),
        ("Month end", f"The bank rec for August still has two open items. Could you look at them by {day(r, 0, 9)} and send me the list?"),
        (f"{n} budget", f"Attached is the latest forecast. We are ${money(r)} over on labor. Thoughts?"),
        ("Newsletter: ten tips for a faster close", "This week: ten tips for a faster close.\n" + "Read more about reconciling faster with fewer steps. " * r.randint(4, 60) + "\nUnsubscribe here."),
    ])
    files = [("Forecast.xlsx", xlsx([["Code", "Item", "Budget", "Actual"], *[[r.randint(100, 999), r.choice(SECOND), r.randint(100, 90000), r.randint(100, 90000)] for _ in range(r.choice([10, 80, 400]))]], "Forecast"))] if "forecast" in b else []
    return s, p, f"{p.replace(' ', '.').lower()}@{OURS}", f"Hi {q.split()[0]},\n\n{b}\n\n{p}", files

def main(out, count, seed=1, scans=0):
    r = random.Random(seed); out = Path(out); out.mkdir(parents=True, exist_ok=True); sent = []
    every = count // scans if scans else 0
    for i in range(count):
        kind = r.random(); refs = ""; when = NOW - timedelta(minutes=int((r.random() ** 2) * 60 * 24 * 200))
        if sent and kind < .22:  # an answer to, or another copy of, an earlier one
            was = r.choice(sent[-400:]); subject, name, addr, body, files, mid, prev = was
            when = min(NOW, prev + timedelta(hours=r.randint(1, 90)))
            how = r.random()
            if how < .75:
                p = r.choice(PEOPLE); quoted = "\n".join("> " + l for l in body.splitlines()[:60])
                say = r.choice(["Thanks, got it.", "Approved, please pay.", "Can you resend the invoice with the PO number?", f"We paid this on {day(r, -10, 0)}.", "Please hold off until I confirm.", f"Following up, this is past due. Please pay by {day(r, 0, 10)}.", "Is this the final amount?"])
                if r.random() < .5: name, addr = p, f"{p.replace(' ', '.').lower()}@{OURS}"
                subject, body, files, refs = ("" if subject.startswith("Re:") else "Re: ") + subject, f"{say}\n\n{name}\n\nOn {prev:%a, %b %d, %Y} wrote:\n{quoted}", [], mid
            else:
                subject = "Reminder: " + subject
        else:
            subject, name, addr, body, files = (sample if kind < .62 else invoice if kind < .78 else statement if kind < .83 else scam if kind < .87 else talk)(r)
        if every and i % every == every - 1:
            files = [*files, (f"scan_{i}.pdf", scan([f"INVOICE {r.randint(1000, 99999)}", "Bill to: Ridgeline Build LLC", *[f"Item {k}   {r.choice(SECOND)}   {money(r, 900)}" for k in range(20)], f"Total due ${money(r)}", f"Due {day(r)}"]))]
        mid = f"<m{seed}-{i}@mail.example>"
        m = EmailMessage(); m["Subject"] = subject.replace("\n", " "); m["From"] = f'"{name}" <{addr}>'; m["To"] = f"Dana Reed <dana@{OURS}>"
        m["Date"] = format_datetime(when); m["Message-ID"] = mid
        if refs: m["In-Reply-To"] = refs; m["References"] = refs
        m.set_content(body)
        if r.random() < .5: m.add_alternative("<html><body>" + "".join(f"<p>{l}</p>" for l in body.splitlines()) + "</body></html>", subtype="html")
        for fn, data in files: m.add_attachment(data, maintype="application", subtype="pdf" if fn.endswith("pdf") else "octet-stream", filename=fn)
        if m.is_multipart(): m.set_boundary(f"b{seed}x{i}")
        (out / f"{i:05d}.eml").write_bytes(m.as_bytes()); sent.append((subject, name, addr, body, files, mid, when))

if __name__ == "__main__": main(sys.argv[1], int(sys.argv[2]), *map(int, sys.argv[3:]))
