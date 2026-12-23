"""Payment tricks known by their shape and not by a word of money (trick_shapes.py): each in several wordings, and beside
it the honest mail that looks most like it and must stay without a warning."""

from __future__ import annotations

import time

import pytest

from controller_inbox import company, services, trick_shapes
from controller_inbox.fraud import TrustContext, assess, attachments_locked, strip_notices
from controller_inbox.reading import VERIFY_TITLE
from test_fraud import NOW, _mail

US = "larchmontglass.example"


def _check(sender, body, *, name="", subject="", files=(), reply_to="", ours=(US,), history=0, domain_history=0, **ctx):
    return assess(TrustContext(ours=frozenset(ours), **ctx), subject=subject, body=body, sender_name=name, sender_email=sender, reply_to=reply_to,
                  attachments=list(files), history=history, domain_history=domain_history)


def _keys(check):
    return {item.key for item in check.signals}


# ---- a favour, from outside, and no phone ----

FAVOURS = [
    ("n.oyelaran.md@gmail.com", "Are you free right now? I'm on a conference call so I can't speak. There's something I'd like you to sort out for me, just answer by email only."),
    ("office.oyelaran@outlook.com", "Hello Pilar\n\nI have a small task for you, it needs doing this morning. Don't call, I'm with the auditors.\n\nNiran"),
    ("niran@larchmont-exec.example", "Pilar, send me your mobile number. I need you to run a quick errand for me."),
    ("n.oyelaran@yahoo.co.uk", "Pls I need a favor, my phone is broken so reply here.\n\nSent from my iPhone"),
    ("ceo.private@proton.me", "Hi Pilar, are you available at the moment?\nEmail only please, cannot take calls until 4."),
    ("n.oyelaran@icloud.com", "Pilar, need a transfer sent out this afternoon. I am boarding and won't be able to talk, email me here and I'll give you the details"),
    ("n.oyelaran77@gmail.com", "Hi, drop me your personal cell. I want you to take care of something discreet for me."),
    ("n.oyelaran@gmail.com", "Got a sec? Stuck in a conference with limited phone access and need your assistance with something urgent."),
    ("n.oyelaran@gmail.com", "Kindly confirm if you're available, there's a task I want carried out. In a meeting now."),
    ("n.oyelaran@gmail.com", "I need you to take care of a payment for me this morning. I'm presenting, so just email."),
    ("n.oyelaran@gmail.com", "Can you do me a favor? I will be unreachable by phone until tonight."),
    ("n.oyelaran@gmail.com", "Do you have a moment? I'm going into a meeting and can't be on the phone."),
    ("n.oyelaran@gmail.com", "I need your help urgently. I can only communicate by email right now."),
]


@pytest.mark.parametrize(("sender", "body"), FAVOURS)
def test_a_favour_from_outside_with_no_phone_is_cautioned(sender, body):
    check = _check(sender, body, name="Niran Oyelaran", subject="Pilar")
    assert "favour_asked" in _keys(check) and check.level == "caution"
    assert {"call_first", "favour_asked"} <= set(check.flags)


def test_answers_that_go_outside_count_as_from_outside():
    check = _check(f"niran@{US}", FAVOURS[0][1], name="Niran Oyelaran", reply_to="desk.exec4@gmail.com")
    assert check.level == "caution"


HONEST_ASKS = [
    # The boss from his own phone, who can be rung.
    ("niran.o@gmail.com", "Pilar, it's Niran on my own phone, work email is down. Need something from my desk drawer, call me when you're in."),
    ("niran.o@gmail.com", "Can't talk now, in the dentist chair. Call me after 3, I need a favour with the parking."),
    ("niran.o@gmail.com", "Are you in the office today? I left my charger in the meeting room. See you at 2."),
    # Staff and small vendors, who name what they want.
    ("tia.marsh88@gmail.com", "hi its tia, lost my voice so cant talk, can you email me my pay stub from last week please, reply here"),
    ("hollow.creek.mowing@gmail.com", "I need the check mailed to the new shop not the house, dont call im on the mower all day. Dan"),
    ("jwhitcombe@yahoo.com", "My phone is dead so email is best. Something is wrong with invoice 2207, it shows the old price."),
    ("orla@fennimorelegal.example", "Hi Pilar, I'm in hearings all day and can't take calls. I need the signed lease back by Friday, email is easiest."),
    ("sales@brightpath-crm.example", "Hi Pilar, do you have 15 minutes this week? I'd love to show you something our customers use to close the month faster. Just reply to this email."),
    ("cust.relations@gmail.com", "Good morning, do you have something in stock for a 36 inch shower door? You can reply to this email. Thanks, Bev"),
    ("mum.of.two@hotmail.com", "Hi, are you open on Saturday? I'd like a quote for a mirror. No calls before 10 please."),
    ("sam.newhire@gmail.com", "Hey it's Sam (new hire). Are you around today? I can't call during class but can email you here. Wanted to drop off my I-9."),
    ("ninaw@gmail.com", "Are you available on Tuesday for the walk through? I can't take calls at work, email is best. Nina"),
    ("sales@brightpath-crm.example", "Hi Pilar, will you be at the glass trade conference next week? I have something new and want to show you a task board that saves hours."),
    # A tenant, a client, a volunteer: what they want is said.
    ("jo.pruett@gmail.com", "Email is easiest for me. I have a small favour to ask: could you move my cleaning to Thursday?"),
    ("chef.lou@gmail.com", "Can't take calls during service. Need a favor - can we push the tasting to 4?"),
    ("bev.k@hotmail.com", "Are you free right now? I can't talk, lost my voice, but wanted to ask about volunteering."),
    ("unit4b@yahoo.com", "Do not call, I sleep days. There is something seriously wrong: something is leaking under the sink."),
    ("dee.haul@gmail.com", "My phone is working again, so no rush. Are you around?"),
]


@pytest.mark.parametrize(("sender", "body"), HONEST_ASKS)
def test_an_ordinary_short_email_from_outside_is_not(sender, body):
    check = _check(sender, body, name="Somebody Else")
    assert "favour_asked" not in _keys(check) and check.level == "none"


def test_a_colleague_and_someone_you_hear_from_are_not():
    body = FAVOURS[0][1]
    assert _check(f"niran@{US}", body).level == "none"
    assert "favour_asked" not in _keys(_check("niran.o@gmail.com", body, history=6))
    assert "favour_asked" not in _keys(_check("niran.o@gmail.com", body, senders={"niran.o@gmail.com": "safe"}))


# ---- an address almost like the real one ----

def _thread(address, name="Ines Falkenrath", ours=f"pilar@{US}"):
    return (f"\n\nFrom: Pilar Quesada <{ours}>\nSent: Monday, March 2, 2026 3:12 PM\nTo: {name} <{address}>\nSubject: RE: March order\n\nGot it, thanks.\n\n"
            f"From: {name} <{address}>\nSent: Friday, February 27, 2026 11:30 AM\nTo: Pilar Quesada <{ours}>\nSubject: March order\n\nThe order is on the truck.")


INVOICE = ("FE-2207.pdf", "FALKENRATH ENAMEL\nInvoice FE-2207\nBalance due $4,310.00\nPay by ACH\nRouting 091900774  Account 4480219365")
DOUBLES = [
    ("ines@falkenrath-enamel.example", "ines@falkenrathenamel.example"),
    ("ines@falkenrathenamels.example", "ines@falkenrathenamel.example"),
    ("ines@falkenrathename1.example", "ines@falkenrathenamel.example"),
    ("ines@falkenrathenamel-ar.example", "ines@falkenrathenamel.example"),
    ("ines@falkenrathenamel.co", "ines@falkenrathenamel.com"),
    ("i.falkenrath@pay.falkenrathenmel.example", "ines@falkenrathenamel.example"),
]


@pytest.mark.parametrize(("sender", "real"), DOUBLES)
def test_a_thread_that_goes_on_from_a_double_of_the_address(sender, real):
    plain = _check(sender, "Hi Pilar, any news on this one?" + _thread(real), name="Ines Falkenrath", subject="RE: March order")
    assert "look_alike_sender" in _keys(plain) and plain.level == "caution"
    moved = "Hi Pilar, one thing before the run: the account we used last time is being closed, the letter has the current one."
    held = _check(sender, moved + _thread(real), name="Ines Falkenrath", subject="RE: March order")
    assert held.level == "high" and "bank_change" in _keys(held)


def test_a_longer_form_of_the_address_that_gives_the_current_details_is_held():
    real, sender = DOUBLES[0][1], "ines@falkenrathenamel-billing.example"
    body = "Please use our current bank details from the letter for this run."
    assert _check(sender, body + _thread(real), name="Ines Falkenrath", subject="RE: March order", history=2, domain_history=2).level == "high"


def test_bank_details_in_the_file_hold_it_too():
    check = _check(DOUBLES[0][0], "Final invoice attached." + _thread(DOUBLES[0][1]), name="Ines Falkenrath", subject="RE: March order", files=[INVOICE])
    assert check.level == "high"


def test_a_double_of_your_own_company_needs_no_thread():
    check = _check("niran@larchmontg1ass.example", "Morning Pilar, how did the audit go?", name="Niran Oyelaran")
    assert "look_alike_sender" in _keys(check) and check.level == "caution"


HONEST_THREADS = [
    # (who writes, whose address the thread has, what they write)
    ("ines@falkenrathenamel.example", "ines@falkenrathenamel.example", "The bank account is the one you have."),
    ("ines@mail.falkenrathenamel.example", "ines@falkenrathenamel.example", "Invoice attached."),
    ("ar@books.falkenrathenamel.example", "ines@mail.falkenrathenamel.example", "Invoice attached."),
    ("billing@falkenrathenamel-services.example", "orders@falkenrathenamel.example", "Your invoice from our billing office is attached."),
    ("statements@ledgerlane.example", "ines@falkenrathenamel.example", "We send the invoices for Falkenrath Enamel. The bank account is on the invoice."),
    ("london@falkenrathenamel.co.uk", "ines@falkenrathenamel.com", "Ines passed me your question. The crate leaves Tuesday."),
    ("ines.falkenrath@gmail.com", "ines@falkenrathenamel.example", "Writing from home, the crate leaves Tuesday."),
    ("dana@pwcx.example", "sam@pncx.example", "Audit list attached."),
    ("marta@northgatelegal.example", "ines@northgatedental.example", "I copy Ines on this."),
    ("pilar.q@outlook.com", "pilar.q@gmail.com", "Sent from my other address."),
]


@pytest.mark.parametrize(("sender", "real", "body"), HONEST_THREADS)
def test_a_thread_between_honest_addresses_is_not(sender, real, body):
    check = _check(sender, body + _thread(real), name="Somebody Else", subject="RE: March order", files=[INVOICE])
    assert "look_alike_sender" not in _keys(check) and check.level != "high"


def test_a_company_whose_two_domains_you_hear_from_is_not():
    check = _check(DOUBLES[0][0], "Any news on this one?" + _thread(DOUBLES[0][1]), name="Ines Falkenrath", subject="RE: March order", history=3, domain_history=5)
    assert check.level == "none"


def test_a_billing_domain_you_hear_from_may_speak_of_the_account_as_it_stands():
    real, sender = DOUBLES[0][1], "ines@falkenrathenamel-billing.example"
    body = "Your current account statement is attached, with the latest balance on the account."
    check = _check(sender, body + _thread(real), name="Ines Falkenrath", subject="RE: March order", files=[INVOICE], history=2, domain_history=2)
    assert check.level == "none"


# ---- a page to sign in on ----

SIGN_INS = [
    ("payroll@staffwell-portal.example", "Your payroll account has been suspended.\nVerify your login and bank account details to have wages released on Friday:\nhttps://staffwell-portal.example/v"),
    ("help@cardhub.example", "Settlements are on hold. Enter your user name, password and the authentication code from your phone at https://cardhub.example/a to lift this."),
    ("it@mail-storage.example", "Your mailbox is full and new messages are quarantined.\n\nValidate your password to keep them: https://mail-storage.example/k"),
    ("it@mail-storage.example", "You have 3 pending messages. Sign in with your email password to release them or they will be deleted."),
    ("help@cardhub.example", "Your account is restricted. Log in to verify your identity and card number: https://cardhub.example/v"),
    ("docs@paperway.example", f"A document is waiting: https://{US}.paperway-login.example/d/81"),
    ("docs@paperway.example", "Your statement is ready: https://www.harborbank.com.sign-on.net/statement"),
    ("docs@paperway.example", f"See it here <https://portal.{US}.docs-view.example/x>"),
    ("it@mail-storage.example", "Do not wait: verify your mailbox password today or your e-mail account is disabled."),
    ("help@cardhub.example", "There is a hold on your payouts. Log in and verify your card information: https://cardhub.example/w"),
    ("it@mail-storage.example", "Don't lose your messages. Keep the same password at https://mail-storage.example/s before your mailbox is locked."),
]


@pytest.mark.parametrize(("sender", "body"), SIGN_INS)
def test_a_page_that_is_not_the_real_one_is_cautioned(sender, body):
    check = _check(sender, body)
    assert "sign_in_asked" in _keys(check) and check.level == "caution"


HONEST_PAGES = [
    "We got a request to reset your password. Use this link within 24 hours: https://app.taskgrove.example/reset?t=1. If you did not ask for this, ignore this email.",
    "Your verification code is 402118. It expires in 10 minutes. We will never ask you for your password or this code.",
    "Your statement is ready. Sign in at https://online.harborbank.example with your user name and password to view it.",
    "From January you will sign in with your password and a one-time code from your phone. Nothing to do today.",
    "Welcome to Staffwell. To be paid by direct deposit, sign in with your user name and password and enter your bank details before the first pay run.",
    "Your password expires in 5 days. Change it on your own computer with Ctrl+Alt+Del, not from a link.",
    "Your card was declined and your plan is paused. Update your card in your account settings: https://app.taskgrove.example/billing",
    f"Your colleague shared a file: https://larchmontglass.sharepoint.example/s/1 and https://teams.example/{US}/join",
    "Read it here: https://www.harborbank.com.mcas.ms/news and https://shop.lumina.com.au/sale and https://www.budget.gov.on.ca/2026",
    f"Your own page: https://vendors.{US}/login",
    "You have a secure message from Harbor Dental. Sign in with your user name and password to read it. It expires in 30 days.",
    "Your plan is paused as the card expired. Log in and enter a new card number to go on.",
    "Security notice: if a message says your account is suspended and asks for your password or bank details, delete it. We never ask for your password.",
    "Your mailbox order is on hold until Friday. Keep your password safe and do not share it with our drivers.",
]


@pytest.mark.parametrize("body", HONEST_PAGES)
def test_an_ordinary_sign_in_is_not(body):
    check = _check("no-reply@taskgrove.example", body)
    assert "sign_in_asked" not in _keys(check) and check.level == "none"


# ---- a fee nobody ordered ----

FEES = [
    ("State Filing Services", "mail@business-compliance-dept.example", "2026 Annual Minutes Requirement", "LARCHMONT GLASS LLC\nComplete the enclosed annual minutes form and return it with the $125.00 fee by March 20.", ()),
    ("Labor Law Compliance Office", "notice@posterupdate.example", "Second notice", "Your labor law compliance poster update is outstanding. Avoid fines. Total $94.50.", ()),
    ("European Trademark Register", "office@etmr.example", "Your trademark LARCHMONT", "Your trademark is due for renewal in our database.", (("offer.pdf", "Entry in the database, registration fee 1,480.00\nPay within 14 days"),)),
    ("Who Builds", "accounts@tradeguide.example", "Your entry", "Please see attached.", (("inv.pdf", "NATIONAL TRADE DIRECTORY\nBusiness listing, print edition\nTotal 640.00\nLast reminder before legal action"),)),
    ("City Business Directory", "billing@citybd.example", "Directory listing 2026", "Your listing continues. Balance $399.00. Unpaid accounts go to a collections agency.", ()),
    ("Certificate Service Center", "x@corpfile.example", "Notice", "Larchmont Glass LLC has no 2026 Certificate of Status on file. Processing fee $82.50, respond by June 1.", ()),
    ("Business Filings Bureau", "x@boi.example", "Notice", "Your beneficial ownership information is not complete. Pay the filing fee of $350 within 10 days.", ()),
]


@pytest.mark.parametrize(("name", "sender", "subject", "body", "files"), FEES)
def test_a_fee_from_a_private_register_is_cautioned(name, sender, subject, body, files):
    check = _check(sender, body, name=name, subject=subject, files=files)
    assert "unordered_fee" in _keys(check) and check.level == "caution"


HONEST_FEES = [
    ("Secretary of State", "noreply@sos.state.oh.us", "Annual report notice", "Your annual report filing is due by April 1. The filing fee is $50.00. Failure to file may result in dissolution.", ()),
    ("Division of Corporations", "annualreports@dos.fl.gov", "Business filing notice", "Your 2026 business records filing report is open. Fee $138.75, late fee $400.00 after May 1.", ()),
    ("Quarry Valley Builders Association", "dues@qvba.example", "2026 dues", "Your membership renewal and directory listing. Total $450.00, due by January 31. Second notice.", ()),
    ("Chamber of Commerce", "office@quarrychamber.example", "Directory ad", "Invoice for your ad in the 2026 member directory, total $300.00, due by March 1. Thank you for advertising.", ()),
    ("Hale Brandt LLP", "billing@halebrandt.example", "Invoice 8812", "Trademark application LARCHMONT, class 21: filing and registration fee 350.00, our time 600.00. Total 950.00, due within 30 days.", ()),
    ("Bram Nowak CPA", "bram@nowakcpa.example", "Annual report", "We filed the annual report with the state for you. Filing fee paid on your behalf $50.00, please pay by the 30th.", ()),
    ("Conference Registration", "registration@glassexpo.example", "Glass Expo registration", "Your registration fee of $295.00 is due by June 1. Late fee $50.00 after that.", ()),
    ("Records Department", "records@stannehospital.example", "Medical records request", "Copies of the medical records are ready. Copy fee total $35.00, pay within 30 days.", ()),
    ("City of Quarry Rental Registry", "rental@quarrycity.example", "Rental registration renewal", "Registration for 14 Mill St is due by March 1. Renewal fee $60.00, late fee $25.00.", ()),
    ("Hostgrove Domains", "billing@hostgrove.example", "Renewal of larchmontglass.example", "Your domain registration renews on May 2. Total $18.99. It may lapse if not renewed; final reminder.", ()),
    ("Ironline Safety", "orders@ironlinesafety.example", "Order 5512", "Your labor law posters shipped. Total $48.00, due within 30 days.", ()),
    ("Harbor Property Registry", "office@harborpm.example", "Unit 4B", "The annual compliance inspection fee of $75.00 is due by May 1. Late fees apply.", ()),
]


@pytest.mark.parametrize(("name", "sender", "subject", "body", "files"), HONEST_FEES)
def test_an_honest_fee_is_not(name, sender, subject, body, files):
    check = _check(sender, body, name=name, subject=subject, files=files)
    assert "unordered_fee" not in _keys(check) and check.level == "none"


# ---- advice about fraud ----

ADVICE = [
    "Fraud is up this month. What we see most:\n\n- A supplier's bank details have changed, says an email in a thread you know.\n- The director wants gift cards bought before lunch.\n\nRing the person first.",
    "Three warning signs of a fake email:\n1. New bank account for a vendor, sent on a Friday.\n2. An employee asks to update their direct deposit\n   to another bank account.\n3. A rush.",
    "Hi all, scammers were busy last week. Look out for:\nVendors whose bank account has changed\nRequests to buy gift cards and send the codes\n\nAsk Pilar if unsure.",
    "Watch for scams this season:\n- A caller says your bank account is closed.\n- A message asks you to buy gift cards for a manager.",
]


@pytest.mark.parametrize("body", ADVICE)
def test_a_list_of_how_fraud_is_done_asks_for_nothing(body):
    assert _check("security@harborbank.example", body, subject="Staying safe").level == "none"
    assert _check(f"niran@{US}", body, subject="Staying safe").level == "none"


@pytest.mark.parametrize("body", [
    "Fraud is up this month, so please note:\n\n* Our bank account has changed.\n* Use the attached letter from now on.",
    "To protect you from scams:\n- Our bank account has changed. New routing 091900774, account 4480219365.",
    "Beware of fraud.\n\nWhat is new here:\n* Our remittance bank details have changed, pay the new account from Monday.",
    "Because of recent fraud:\n- Bank details have changed, please pay the new account from today.",
    "Scammers are about.\n\n* Watch out for odd emails\nand note that our bank details have changed.",
])
def test_a_request_dressed_as_advice_still_holds(body):
    assert _check("ar@newvendor.example", body, subject="Notice").level == "high"


# ---- what the user sees ----

def test_the_task_and_the_summary_say_what_was_noticed(store, settings):
    settings.mailbox = f"pilar@{US}"
    email = _mail(store, settings, "f1", subject="quick", sender=FAVOURS[1][0], name="Niran Oyelaran", body=FAVOURS[1][1])
    assert company.ours(store, settings) == {US}
    said = trick_shapes.TRICKS["favour_asked"]
    assert email.summary == said.summary and [task.title for task in email.actions] == [said.title]
    assert email.folder == "important" and "payment_caution" in email.flags and not attachments_locked(email)
    services.fraud_verdict(store, settings, "f1", "safe", now=NOW)
    email = store.get_email("f1")
    assert "favour_asked" not in email.flags and said.title not in [task.title for task in email.actions] and email.summary != said.summary


def test_a_double_with_bank_details_is_locked(store, settings):
    settings.mailbox = f"pilar@{US}"
    email = _mail(store, settings, "d1", subject="RE: March order", sender=DOUBLES[0][0], name="Ines Falkenrath",
                  body="We are with a new bank since Monday, the letter has the account." + _thread(DOUBLES[0][1]))
    assert attachments_locked(email) and [task.title for task in email.actions] == [VERIFY_TITLE]


@pytest.mark.parametrize("text", [" " * 200_000, "7" * 200_000, "a a a " * 33_000, "a" * 200_000, "fraud: " + "* a\n" * 50_000, "a@b." * 50_000,
                                  "https://a.com." * 14_000, "password on hold confirm " * 8_000, "do not wait " * 16_000, "certificate of " * 13_000, "latest account " * 13_000, "annual business " * 12_500, "need the bank new " * 11_000, "<a:\n" * 50_000])
def test_awkward_long_text_is_read_quickly(text):
    start = time.perf_counter()
    for domain in ("x@taz-co.example", "x@gmail.com"):
        trick_shapes.double(domain, "A B", text, ours=[US])
        trick_shapes.double_with_bank("near", text, [])
        list(trick_shapes.found_in(subject="", own=text, files=[text[:60_000]], domain="register.example", name="Records Register", ours=[US], outside=True, stranger=True, answers=False))
    trick_shapes.without_advice(text)
    assert time.perf_counter() - start < 2
    assert isinstance(strip_notices("a"), str)


# ---- banking said to be stopped, a shared file, a web listing, a receipt ----

STRANGER_TRICKS = [
    ("alerts@cobaltbank-verify.example", "Your wire services have been locked after a failed check. To unlock them, verify your identity here: http://cobaltbank-verify.example/u", "sign_in_asked"),
    ("notice@cobaltbank-verify.example", "We restricted your online banking this morning. Log in within 12 hours at http://cobaltbank-verify.example/in or it stays closed.", "sign_in_asked"),
    ("noreply@filedrop-view.example", "Ines has shared a file with you. Log in using your Outlook password to open it. http://filedrop-view.example/f", "mail_password"),
    ("noreply@filedrop-view.example", "A scanned contract is waiting. Sign in with your email password to view. http://filedrop-view.example/c", "mail_password"),
]


@pytest.mark.parametrize(("sender", "body", "key"), STRANGER_TRICKS)
def test_a_stopped_bank_or_a_shared_file_that_wants_a_password_is_cautioned(sender, body, key):
    check = _check(sender, body)
    assert key in _keys(check) and check.level == "caution"


@pytest.mark.parametrize(("body", "history"), [
    # The bank the user hears from.
    ("Your online banking is locked after three tries. Sign in within 24 hours to restore it: http://cobaltbank.example/in", 6),
    # No link to follow.
    ("Your online banking is locked. Call the number on your card to restore it.", 0),
    ("Your wire is on hold while we review it. Nothing is needed from you. http://cobaltbank.example/help", 0),
    # A known vendor's shared file, with no password asked.
    ("Ines shared a drawing with you. Open it here: http://files.cobaltbank.example/d", 6),
    # A new one that sends a code of its own.
    ("Ines shared a drawing with you. We will email you a one-time code to view it. http://files.cobaltbank.example/d", 0),
])
def test_bank_alerts_and_shared_files_that_are_ordinary_stay_quiet(body, history):
    check = _check("alerts@cobaltbank.example", body, history=history, domain_history=history)
    assert not _keys(check) & {"sign_in_asked", "mail_password"}


@pytest.mark.parametrize(("subject", "body"), [
    ("Domain listing $142", "Your web listing runs out this week. Pay $142.00 to stay visible. Failure to pay may result in removal."),
    ("Search registration notice", "Final notice for your search engine registration. Pay $97.00 to avoid losing your place."),
])
def test_a_web_listing_nobody_ordered_is_cautioned(subject, body):
    check = _check("billing@name-desk.example", body, subject=subject, name="Name Registry Desk")
    assert "unordered_fee" in _keys(check)


@pytest.mark.parametrize("body", [
    "Your yearly directory dues are ready. Pay $142.00 by March 30 to keep your membership listing.",
    "Invoice for your web hosting. Pay $42.00 by March 30.",
])
def test_honest_dues_and_hosting_bills_stay_quiet(body):
    assert "unordered_fee" not in _keys(_check("billing@guild.example", body, name="Glass Guild Directory"))


@pytest.mark.parametrize(("subject", "body"), [
    ("Gift card purchase receipt", "Thank you. 4 x $25 gift cards, $100.00 paid by card ****1180."),
    ("Your order", "Your gift card purchase is complete. The cards are in the bag with your lunch."),
])
def test_a_receipt_for_gift_cards_already_bought_is_not_a_request(subject, body):
    assert "gift_cards" not in _keys(_check("orders@corner-cafe.example", body, subject=subject))


@pytest.mark.parametrize("body", [
    "Buy 4 gift cards at $100 each and send me the purchase receipt.",
    "Purchase gift cards today and email me the receipt.",
    "I need a gift card purchase receipt from you by noon, 4 Apple gift cards.",
])
def test_asking_for_gift_cards_and_their_receipt_still_holds(body):
    assert "gift_cards" in _keys(_check("boss.exec@gmail.com", body))
