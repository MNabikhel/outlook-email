"""Microsoft 365 mail through Microsoft Graph (needs an app registered by IT), read only.

CloseDesk asks Microsoft only to sign in and read mail (``DELEGATED_SCOPES``), and every request it makes is a
GET: it never changes, files, flags or sends anything in the mailbox. ``tests/test_graph_read_only.py`` checks
this file for any other request.
"""

from __future__ import annotations

import base64
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx

from controller_inbox.clock import parse_stamp
from controller_inbox.config import write_whole
from controller_inbox.extract import html_to_text
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox import links, mail_parts
from controller_inbox.patterns import module_when_used

msal = module_when_used("msal")
requests = module_when_used("requests")  # what MSAL signs in with


GRAPH_BASE = "https://graph.microsoft.com/v1.0"
# MSAL asks for "offline_access" (the refresh token) by itself and refuses a sign-in that names it, or
# "openid" or "profile", so they are not listed here.
DELEGATED_SCOPES = ["User.Read", "Mail.Read"]
APP_SCOPES = ["https://graph.microsoft.com/.default"]
# The digest earlier versions mailed to this mailbox: it is not read back as mail.
DIGEST_SUBJECT = "CloseDesk daily digest — "


class GraphError(RuntimeError):
    """``status``: what Microsoft answered (HTTP), 0 when it is something else."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


SIGN_IN = (
    "Microsoft 365 needs you to sign in again before CloseDesk can read your mail there. In Settings → Sync inbox, "
    "click Sign in to Microsoft 365."
)
SIGN_IN_PAGE = "https://microsoft.com/devicelogin"
RAN_OUT = {"expired_token", "code_expired", "authorization_pending"}  # what a code nobody typed in time ends as
AGAIN = "CloseDesk tries again the next time it reads mail."
NOT_REACHED = f"CloseDesk couldn't reach Microsoft 365. Check that this computer is online. {AGAIN}"
NOT_NOW = f"Microsoft 365 is too busy to answer just now. {AGAIN}"
NOT_ALLOWED = "Microsoft 365 didn't let CloseDesk read this mailbox. Ask your IT team to allow CloseDesk to read its mail."
NOT_READ = f"Microsoft 365 mail couldn't be read this time. {AGAIN} If it stays, tell your IT team."


def said(exc: BaseException) -> str:
    """Why Microsoft 365 couldn't be read, in plain words. What it answered itself, for IT, is in CloseDesk's log."""
    if isinstance(exc, GraphError):
        if str(exc) == SIGN_IN or exc.status == 401:
            return SIGN_IN
        if exc.status == 403:
            return NOT_ALLOWED
        if exc.status == 429 or exc.status >= 500:
            return NOT_NOW
    if isinstance(exc, (httpx.TransportError, requests.ConnectionError, requests.Timeout)):
        return NOT_REACHED
    return NOT_READ


class GraphClient:
    def __init__(
        self,
        *,
        client_id: str,
        tenant_id: str = "common",
        client_secret: str = "",
        mailbox: str = "",
        cache_path: Path | None = None,
        timeout: float = 30.0,
        interactive: bool = False,
    ):
        self.interactive = interactive  # someone is at the terminal to sign in (``auth``)
        self.client_id = client_id
        self.tenant_id = tenant_id or "common"
        self.client_secret = client_secret
        self.mailbox = mailbox
        self.cache_path = cache_path
        self.timeout = timeout
        self._cache = msal.SerializableTokenCache()
        if cache_path and cache_path.exists():
            self._cache.deserialize(cache_path.read_text(encoding="utf-8"))
        authority = f"https://login.microsoftonline.com/{self.tenant_id}"
        if client_secret:
            self.app = msal.ConfidentialClientApplication(
                client_id,
                authority=authority,
                client_credential=client_secret,
                token_cache=self._cache,
            )
        else:
            self.app = msal.PublicClientApplication(
                client_id,
                authority=authority,
                token_cache=self._cache,
            )

    def _persist_cache(self) -> None:
        if self.cache_path and self._cache.has_state_changed:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            write_whole(self.cache_path, self._cache.serialize())

    def acquire_token(self, *, device_code_printer=None) -> str:
        """The token to read mail with. A sign-in that has run out asks for a new one only where someone is there to
        give it: a run in the background says so at once (``SIGN_IN``) rather than wait for a code nobody sees."""
        if self.client_secret:
            result = self.app.acquire_token_for_client(scopes=APP_SCOPES)
        else:
            accounts = self.app.get_accounts()
            result = None
            if accounts:
                result = self.app.acquire_token_silent(DELEGATED_SCOPES, account=accounts[0])
            if not result and not self.interactive and device_code_printer is None:
                raise GraphError(SIGN_IN)
            if not result:
                flow = self.begin_sign_in()
                (device_code_printer or print)(flow["message"])
                result = self.app.acquire_token_by_device_flow(flow)
                self._keep_only(result)
        if not result or "access_token" not in result:
            raise GraphError(result.get("error_description") if result else "No token returned")
        self._persist_cache()
        return result["access_token"]

    def begin_sign_in(self) -> dict[str, Any]:
        """What Microsoft gives for a new sign-in: ``user_code`` to type at ``verification_uri``."""
        flow = self.app.initiate_device_flow(scopes=DELEGATED_SCOPES)
        if "user_code" not in flow:
            raise GraphError(f"Could not start device login: {flow}")
        return flow

    def finish_sign_in(self, flow: dict[str, Any]) -> tuple[str, str]:
        """Waits until the code is typed at Microsoft, and keeps the sign-in: who signed in, and
        Microsoft's name for why it wasn't finished ("" when it was)."""
        while True:
            try:
                result = self.app.acquire_token_by_device_flow(flow) or {}
                break
            except (requests.ConnectionError, requests.Timeout):
                # Offline for a moment while the code is typed (often on another device): asked again while it lasts.
                if flow.get("expires_at", 0) < time.time():
                    raise
                time.sleep(flow.get("interval", 5))
        if "access_token" not in result:
            return "", str(result.get("error") or "no token")
        self._keep_only(result)
        self._persist_cache()
        return str((result.get("id_token_claims") or {}).get("preferred_username") or ""), ""

    def _keep_only(self, result: dict[str, Any] | None) -> None:
        """Whoever just signed in is whose mail is read from now on: the first sign-in kept is the one used, so those of
        anyone else are let go."""
        who = ((result or {}).get("id_token_claims") or {}).get("oid")
        accounts = self.app.get_accounts() if who else []
        if any(account.get("local_account_id") == who for account in accounts):
            for account in accounts:
                if account.get("local_account_id") != who:
                    self.app.remove_account(account)

    def _user_root(self) -> str:
        if self.mailbox:
            return f"/users/{self.mailbox}"
        return "/me"

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        """A GET from Microsoft Graph: the only kind of request CloseDesk makes there (it only reads)."""
        token = self.acquire_token()
        headers = kwargs.pop("headers", {})
        headers["Authorization"] = f"Bearer {token}"
        url = path if path.startswith("http") else f"{GRAPH_BASE}{path}"
        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(url, headers=headers, **kwargs)
        if response.status_code == 429:
            raise GraphError("Microsoft Graph throttled the request (HTTP 429). Wait and retry.", 429)
        if response.status_code >= 400:
            # With an app's own secret nobody signs in here: refused is refused, and for IT.
            status = 403 if response.status_code == 401 and self.client_secret else response.status_code
            raise GraphError(f"Graph {response.status_code}: {response.text[:800]}", status)
        return response

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.get(path, params=params).json()

    def get_bytes(self, path: str) -> bytes:
        return self.get(path).content

    def signed_in_user(self) -> dict[str, Any]:
        if self.mailbox:
            return self.get_json(f"/users/{self.mailbox}")
        return self.get_json("/me")


class GraphMailbox:
    def __init__(self, client: GraphClient):
        self.client = client
        self._own_addresses: set[str] | None = None
        self._meeting_messages: set[str] = set()  # meeting requests, updates and cancellations (eventMessage)
        self._bodies: dict[str, tuple[bytes, str]] = {}  # the HTML (packed) and sender of the mail whose body shows pictures
        self._answers: dict[str, Any] = {}  # what was asked about the files of the message being read

    def list_messages(self, received_after: datetime | None = None) -> Iterable[RawMessage]:
        # Graph rejects a sort on a property unless the filter names it first ("InefficientFilter"),
        # so receivedDateTime always leads, with an open lower bound when there is no cursor.
        since = received_after or datetime(1970, 1, 1, tzinfo=timezone.utc)
        stamp = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        filters = [f"receivedDateTime ge {stamp}", "isDraft eq false"]
        params = {
            "$top": "50",
            "$orderby": "receivedDateTime desc",
            "$select": (
                "id,subject,from,replyTo,receivedDateTime,body,bodyPreview,hasAttachments,"
                "importance,isRead,conversationId,internetMessageId,toRecipients,ccRecipients"
            ),
            "$filter": " and ".join(filters),
        }
        url = f"{self.client._user_root()}/messages"
        while url:
            payload = self.client.get_json(url, params=params)
            params = None
            for item in payload.get("value", []):
                raw = self._to_raw(item)
                if not self._own_digest(raw):
                    yield raw
            url = payload.get("@odata.nextLink")

    def _own_digest(self, raw: RawMessage) -> bool:
        """CloseDesk's digest sent to this mailbox: the digest's subject, from the mailbox's own address. Anyone can
        write that subject, so mail from elsewhere under it is still read."""
        if not raw.subject.startswith(DIGEST_SUBJECT):
            return False
        if self._own_addresses is None:
            try:
                user = self.client.signed_in_user()
            except Exception:
                user = {}
            found = [user.get("mail"), user.get("userPrincipalName"), getattr(self.client, "mailbox", "")]
            self._own_addresses = {str(address).lower() for address in found if address}
        return raw.sender_email.lower() in self._own_addresses

    def _asked(self, what: str, ask: Callable[[], Any]) -> Any:
        """The answer about a message's files, asked for once though they are read in two ways (mail_parts.both_ways)."""
        if what not in self._answers or not mail_parts.as_before():
            self._answers[what] = ask()
        return self._answers[what]

    def get_attachments(self, message_id: str) -> list[RawAttachment]:
        from controller_inbox.body_pictures import BodyPictures, is_picture
        from controller_inbox.folder_mail import mail_file_attachments, not_read_note, typed_name

        if not mail_parts.as_before():
            self._answers = {}
        payload = self._asked("files", lambda: self.client.get_json(f"{self.client._user_root()}/messages/{message_id}/attachments"))
        packed, sender = self._asked("body", lambda: self._bodies.pop(message_id, (b"", "")))
        pictures = BodyPictures(zlib.decompress(packed).decode("utf-8", "replace") if packed else "", sender)
        attachments: list[RawAttachment] = []
        for item in payload.get("value", []):
            odata_type = item.get("@odata.type", "")
            if odata_type.endswith("fileAttachment") or item.get("contentBytes"):
                content = base64.b64decode(item.get("contentBytes") or "")
                name = item.get("name") or ""
                ctype = item.get("contentType") or ""
                cid = str(item.get("contentId") or "")
                shown = bool(item.get("isInline")) and is_picture(ctype, name)
                if shown and not pictures.keeps(name, content, cid):
                    # A signature's logo, left out as the .msg/.eml readers leave it out.
                    continue
                name = typed_name(name or "untitled", ctype, content)
                mail = mail_file_attachments(name, ctype, content)
                if mail is not None:  # an email attached as a file, or the files Outlook packed in a winmail.dat
                    for att in mail:
                        att.id = f"{item.get('id') or name}:{att.filename}"
                    attachments.extend(mail)
                    continue
                attachments.append(
                    RawAttachment(
                        id=item.get("id") or name,
                        filename=name,
                        content_type=ctype or "application/octet-stream",
                        size_bytes=int(item.get("size") or len(content)),
                        content=content,
                        quoted=shown and pictures.quotes(cid),
                    )
                )
            elif odata_type.endswith("itemAttachment"):
                attachments.extend(self._item_attachment(message_id, item))
            else:
                # A file shared as a link (referenceAttachment): Microsoft 365 gives its name, not the file.
                note = not_read_note(item.get("name") or "", item.get("sourceUrl") or "", link=odata_type.endswith("referenceAttachment"))
                note.id = item.get("id") or note.id
                attachments.append(note)
        if message_id in self._meeting_messages and not any(_calendar_file(att) for att in attachments):
            attachments.extend(self._meeting_calendar(message_id))
        return attachments

    def _meeting_calendar(self, message_id: str) -> list[RawAttachment]:
        """A meeting request's invitation: Microsoft 365 attaches no .ics to it, the calendar is only in the
        message's MIME (``$value``, which Mail.Read reads), kept as the invite file it is. [] when it can't be read:
        the email is still read."""
        from controller_inbox.folder_mail import _eml_content, parsed_mail

        try:
            mime = self._asked("mime", lambda: self.client.get_bytes(f"{self.client._user_root()}/messages/{message_id}/$value"))
            _body, files = _eml_content(parsed_mail(mime or b""))
        except Exception:
            return []
        return [att for att in files if _calendar_file(att)][:1]

    def _item_attachment(self, message_id: str, item: dict[str, Any]) -> list[RawAttachment]:
        """A forwarded email (or other Outlook item) attached as an item. ``$value`` is its MIME,
        read like a forwarded .eml: its text, then the files it carried."""
        from controller_inbox.folder_mail import forwarded_attachments, parsed_mail

        item_id = item.get("id") or item.get("name") or "item"
        name = item.get("name") or "forwarded item"
        mime = self._asked(f"file {item_id}", lambda: self.client.get_bytes(f"{self.client._user_root()}/messages/{message_id}/attachments/{item_id}/$value"))
        inner = parsed_mail(mime or b"")
        found = forwarded_attachments(inner, name)
        for att in found:
            att.id = f"{item_id}:{att.filename}"
        return found

    def _to_raw(self, item: dict[str, Any]) -> RawMessage:
        sender = (item.get("from") or {}).get("emailAddress") or {}
        meeting = "eventmessage" in str(item.get("@odata.type") or "").lower()
        if meeting:
            self._meeting_messages.add(item["id"])
        body = item.get("body") or {}
        content = body.get("content") or ""
        shows_pictures = False
        if (body.get("contentType") or "").lower() == "html":
            text = html_to_text(content)
            shows_pictures = "cid:" in content.lower()
        else:
            text = content
        if shows_pictures:
            self._bodies[item["id"]] = (zlib.compress(content.encode("utf-8", "replace")), sender.get("name") or "")
        received_dt = parse_stamp(item.get("receivedDateTime")) or datetime.now(timezone.utc)
        return RawMessage(
            id=item["id"],
            subject=item.get("subject") or "(no subject)",
            sender_name=sender.get("name") or "",
            sender_email=sender.get("address") or "",
            received_at=received_dt,
            body_text=text,
            body_preview=item.get("bodyPreview") or text[:240],
            has_attachments=bool(item.get("hasAttachments")) or meeting,  # a meeting request's calendar is read with them
            outlook_importance=(item.get("importance") or "normal").lower(),
            is_read=bool(item.get("isRead")),
            conversation_id=item.get("conversationId") or "",
            internet_message_id=item.get("internetMessageId") or "",
            source="graph",
            reply_to=_reply_to(item, sender.get("address") or ""),
            attachments=[],
            # Who it went to: Microsoft 365 gives no reply headers here, so who took part in a conversation is
            # told from its senders and recipients (links.new_domains).
            threading=links.threading(to=_recipients(item)),
            has_pictures=shows_pictures,
        )


def _calendar_file(att: RawAttachment) -> bool:
    return (att.filename or "").lower().endswith((".ics", ".vcs")) or "calendar" in (att.content_type or "").lower()


def _recipients(item: dict[str, Any]) -> list[str]:
    found = []
    for field in ("toRecipients", "ccRecipients"):
        for entry in item.get(field) or []:
            address = ((entry or {}).get("emailAddress") or {}).get("address") or ""
            if "@" in address:
                found.append(address.strip().lower())
    return list(dict.fromkeys(found))


def _reply_to(item: dict[str, Any], sender: str) -> str:
    """Where replies go, for the fraud check: the first Reply-To address that isn't the sender's own."""
    addresses = [
        ((entry or {}).get("emailAddress") or {}).get("address") or "" for entry in item.get("replyTo") or []
    ]
    others = [address.strip().lower() for address in addresses if "@" in address and address.strip().lower() != sender.strip().lower()]
    return others[0] if others else ""
