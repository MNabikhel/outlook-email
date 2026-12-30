from __future__ import annotations

import ipaddress
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, field_validator, model_validator

from controller_inbox.clock import AUTO, effective_timezone, is_timezone
from pydantic_settings import BaseSettings, SettingsConfigDict


PROFILES = {
    "general": "General — any inbox",
    "finance": "Finance & accounting — adds month-end and close",
}


def _on_this_network(host: str) -> bool:
    name = host.rsplit("@", 1)[-1]
    name = name[1:].split("]", 1)[0] if name.startswith("[") else name.rsplit(":", 1)[0]
    name = name.lower()
    if name == "localhost" or name.endswith((".local", ".lan", ".home")) or "." not in name:
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified


def write_whole(path: Path, text: str | bytes) -> None:
    """Write a file so that it is there whole or as it was before, also when CloseDesk is closed part way."""
    part = path.with_name(f"{path.name}.part")
    def write(to: Path) -> None:
        to.write_bytes(text) if isinstance(text, bytes) else to.write_text(text, encoding="utf-8")

    write(part)
    try:
        os.replace(part, path)
    except PermissionError:  # Windows, while another program has the file open: written into, which it often allows
        write(path)
        part.unlink(missing_ok=True)


def _plain_path(value: str | Path) -> str | Path:
    """A folder from .env, refused with a clear message when it holds a control character: a Windows path in double
    quotes ("C:\\Users\\nancy") has its \\n read as a new line."""
    if isinstance(value, str) and re.search(r"[\x00-\x1f]", value):
        raise ValueError(
            f"The folder {value!r} has a control character in it. In .env, write Windows paths without quotes or in "
            "single quotes: CONTROLLER_INBOX_DATA_DIR='C:\\Users\\you\\CloseDesk data'."
        )
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CONTROLLER_INBOX_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
        # A line left as "NAME=" (uncommented from .env.example) means the default, not an empty number.
        env_ignore_empty=True,
    )

    data_dir: Path = Path("./data")
    inbox_dir: Path = Path("./inbox")
    # The AP cost code workbook's folder. Empty = "AP cost codes" beside the inbox folder.
    cost_codes_dir: Path | None = None
    # ``auto`` follows this computer. A saved Setup choice or CONTROLLER_INBOX_TIMEZONE overrides it.
    timezone: str = AUTO
    host: str = "127.0.0.1"
    port: int = Field(8765, ge=1, le=65535)
    # Extra names or addresses the dashboard answers on when HOST is beyond this computer (comma-separated).
    # This computer's own names and addresses are always allowed; "*" is not accepted.
    allowed_hosts: str = ""
    poll_seconds: int = 120
    lookback_hours: int = 72
    high_amount: float = 10_000.0
    vip_senders: str = ""
    trusted_domains: str = ""
    digest_hour: int = 7
    mailbox: str = ""
    llm: bool | None = None
    llm_model: str = "local-model"
    llm_base_url: str = "http://127.0.0.1:1234/v1"
    llm_api_key: str = ""
    llm_timeout: float = 90.0
    llm_max_prompt_chars: int = 6000
    llm_max_tokens: int = 450
    overnight_batch: int = 40
    # Long attachments the model summarizes per overnight run, so "summarize this file" answers at once. 0 = none.
    overnight_file_summaries: int = 20
    # Pairs of emails the local model is asked about per run, to link mail nothing else ties together (link_judge.py).
    overnight_ai_links: int = 30
    # Search by meaning uses an embedding model on the local server (LM Studio ships nomic-embed-text).
    # Empty = find one there; "off" = keyword search only. The URL defaults to the chat server's.
    embedding_model: str = ""
    embedding_base_url: str = ""
    digest_lookback_days: int = 1
    profile: str = "general"
    chat_max_tokens: int = 500
    # The model's context window in tokens when the server doesn't report it (LM Studio does).
    chat_context_tokens: int = 0
    # Enough for most attachments to be read whole. LM Studio models loaded with less are reloaded with this; 0 = leave as loaded.
    min_context_tokens: int = 16384
    # A question about a file's tables is first turned into a query the model writes and CloseDesk runs exactly
    # (one short extra call). table_query_thinking lets a model that can think do so first: right about twice
    # as often on the hardest questions (which row and column a question means), but some 600 tokens slower
    # per question, so it is off unless asked for.
    table_queries: bool = True
    table_query_thinking: bool = False
    # A model that can see (Qwen3.5, Gemma 3) also reads scanned pages and pictures, beside OCR (vision.py).
    # "auto": overnight, and while a question waits when that's quick; "ask": only when asked, with the time it'd
    # take; "off": never.
    vision_mode: str = "auto"
    # The model that reads pages ("" = automatic: a document reader such as OvisOCR2 when LM Studio has it, else the
    # chat model when it can see). Setup saves the choice.
    vision_model: str = ""
    # How long the overnight run may spend reading scanned pages with the vision model. Process new mail reads only
    # what takes this computer under a minute, and starting CloseDesk reads none, so nobody waits on it.
    vision_minutes_per_run: float = 30.0
    # Once a day, while CloseDesk is open, ask GitHub for the newest version's number (updates.py). Nothing about the
    # mail is sent. False: never ask; Settings then says nothing about newer versions.
    update_check: bool = True

    # Read with or without the CONTROLLER_INBOX_ prefix, from the environment or .env (.env.example has them without).
    azure_client_id: str = Field("", validation_alias=AliasChoices("CONTROLLER_INBOX_AZURE_CLIENT_ID", "AZURE_CLIENT_ID", "azure_client_id"))
    azure_tenant_id: str = Field("common", validation_alias=AliasChoices("CONTROLLER_INBOX_AZURE_TENANT_ID", "AZURE_TENANT_ID", "azure_tenant_id"))
    azure_client_secret: str = Field(
        "", validation_alias=AliasChoices("CONTROLLER_INBOX_AZURE_CLIENT_SECRET", "AZURE_CLIENT_SECRET", "azure_client_secret")
    )
    openai_api_key: str = Field("", validation_alias=AliasChoices("CONTROLLER_INBOX_OPENAI_API_KEY", "OPENAI_API_KEY", "openai_api_key"))

    @field_validator("data_dir", "inbox_dir", mode="before")
    @classmethod
    def _path(cls, value: str | Path) -> Path:
        return Path(_plain_path(value)).expanduser()

    @field_validator("cost_codes_dir", mode="before")
    @classmethod
    def _optional_path(cls, value: str | Path | None) -> Path | None:
        return Path(_plain_path(value)).expanduser() if value and str(value).strip() else None

    @field_validator("high_amount", mode="before")
    @classmethod
    def _amount(cls, value):
        """10,000 or $10,000 as written in .env."""
        return re.sub(r"[,$\s]", "", value) if isinstance(value, str) else value

    @field_validator("vision_mode", mode="before")
    @classmethod
    def _vision_mode(cls, value) -> str:
        text = str(value or "").strip().lower()
        return text if text in {"auto", "ask", "off"} else "auto"

    @field_validator("vision_model", mode="before")
    @classmethod
    def _vision_model(cls, value) -> str:
        text = str(value or "").strip()
        return "" if text.lower() == "auto" else text

    @field_validator("llm", mode="before")
    @classmethod
    def _llm_mode(cls, value):
        """``auto`` (the default) means: use the local model when one is answering."""
        if value is None or (isinstance(value, str) and value.strip().lower() in {"", "auto"}):
            return None
        return value

    @field_validator("llm_base_url", mode="before")
    @classmethod
    def _base_url(cls, value) -> str:
        """Accept any URL LM Studio shows (…/v1/chat/completions, …/api/v1/chat, host:port) as the /v1 base."""
        text = str(value or "").strip().rstrip("/")
        if not text:
            return "http://127.0.0.1:1234/v1"
        if "://" not in text:
            text = "http://" + text
        scheme, rest = text.split("://", 1)
        host, _, path = rest.partition("/")
        path = "/" + path if path else ""
        path = re.sub(r"/(chat/completions|completions|responses|models|embeddings)$", "", path)
        # Hosted gateways such as OpenRouter really live under /api/v1; only a server on
        # this machine or network is LM Studio's native /api/vN address.
        if _on_this_network(host):
            path = re.sub(r"^/api/v\d+(/chat|/models)?$", "", path)
        return f"{scheme}://{host}{path or '/v1'}"

    @field_validator("embedding_base_url", mode="before")
    @classmethod
    def _embedding_url(cls, value) -> str:
        """Read like the chat URL; empty still means use the chat server's."""
        return cls._base_url(value) if str(value or "").strip() else ""

    @field_validator("timezone", mode="before")
    @classmethod
    def _timezone(cls, value) -> str:
        text = str(value or AUTO).strip()
        if not text or text.lower() == AUTO:
            return AUTO
        return text if is_timezone(text) else AUTO

    @field_validator("profile", mode="before")
    @classmethod
    def _profile(cls, value) -> str:
        text = str(value or "general").strip().lower()
        return text if text in PROFILES else "general"

    @model_validator(mode="after")
    def _tenant(self) -> "Settings":
        self.azure_tenant_id = self.azure_tenant_id or "common"
        return self

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(effective_timezone(self.timezone))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "closedesk.db"

    @property
    def token_cache_path(self) -> Path:
        return self.data_dir / "msal_token_cache.bin"

    @property
    def digest_dir(self) -> Path:
        return self.data_dir / "digests"

    @property
    def overnight_dir(self) -> Path:
        return self.data_dir / "overnight"

    @property
    def training_path(self) -> Path:
        return self.data_dir / "training" / "corrections.jsonl"

    @property
    def inbox_incoming(self) -> Path:
        return self.inbox_dir / "incoming"

    @property
    def inbox_attachments(self) -> Path:
        return self.inbox_dir / "attachments"

    @property
    def inbox_processed(self) -> Path:
        return self.inbox_dir / "processed"

    @property
    def inbox_extracted(self) -> Path:
        return self.inbox_dir / "extracted"

    @property
    def inbox_failed(self) -> Path:
        return self.inbox_dir / "failed"

    @property
    def cost_codes_folder(self) -> Path:
        return self.cost_codes_dir or self.inbox_dir.parent / "AP cost codes"

    @property
    def llm_mode(self) -> str:
        if self.llm is None:
            return "auto"
        return "on" if self.llm else "off"

    @property
    def vip_list(self) -> list[str]:
        """Addresses or domains, separated by commas, semicolons (as Outlook copies a list) or spaces.

        Each is looked for anywhere in a sender's address, so a list copied from Outlook ("Chen, Maya <maya@taz.com>;
        Bob Lee <bob@taz.com>") counts by its addresses alone: the words of a name would match strangers ("lee" in
        colleen@…). A single word on its own ("treasurer") still counts, as it always has."""
        pasted = "<" in self.vip_senders  # names beside addresses, as Outlook copies them
        found: list[str] = []
        for entry in re.split(r"[,;]+", self.vip_senders):
            words = [word.strip("<>'\"") for word in entry.split()]
            found += [word for word in words if "@" in word or "." in word or (len(words) == 1 and not pasted)]
        return [word.lower() for word in found if word]

    @property
    def trusted_domain_list(self) -> list[str]:
        """Domains from the setting (``@taz.com`` or ``taz.com``) plus this mailbox's own domain."""
        found = [part.strip().lower().lstrip("@").strip(".") for part in re.split(r"[,;\s]+", self.trusted_domains)]
        if "@" in self.mailbox:
            found.append(self.mailbox.rsplit("@", 1)[1].strip().lower())
        return list(dict.fromkeys(part for part in found if "." in part))

    @property
    def graph_configured(self) -> bool:
        return bool(self.azure_client_id)

    def ensure_data_dir(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.digest_dir.mkdir(parents=True, exist_ok=True)
        self.overnight_dir.mkdir(parents=True, exist_ok=True)
        self.training_path.parent.mkdir(parents=True, exist_ok=True)
        for folder in (
            self.inbox_incoming,
            self.inbox_attachments,
            self.inbox_processed,
            self.inbox_extracted,
            self.inbox_failed,
        ):
            folder.mkdir(parents=True, exist_ok=True)
        from controller_inbox.cost_codes import ensure_workbook

        ensure_workbook(self)


def long_form(full: str) -> str:
    """A whole Windows path in the form Windows opens whatever its length: as it is written it refuses one of 260
    characters or more, unless long paths were turned on for the computer."""
    if full.startswith("\\\\?\\"):
        return full
    return "\\\\?\\UNC" + full[1:] if full.startswith("\\\\") else "\\\\?\\" + full


def plain_form(full: str) -> str:
    """A Windows path as people write it, without what ``long_form`` puts before it."""
    if full.startswith("\\\\?\\UNC\\"):
        return "\\" + full[7:]
    return full.removeprefix("\\\\?\\")


def long_path(path: Path) -> Path:
    """``path``, on Windows in its long form, so a long file name in a deep folder can be kept and found."""
    return Path(long_form(os.path.abspath(path))) if os.name == "nt" else path


def load_settings() -> Settings:
    settings = Settings()
    settings.ensure_data_dir()
    return settings
