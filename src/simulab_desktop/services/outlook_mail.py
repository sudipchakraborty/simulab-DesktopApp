"""@brief Submit an attachment through the user's configured classic Outlook account."""

from base64 import b64encode
import json
import os
from pathlib import Path
import re
import subprocess
import sys


_LOCAL_PART = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*")
_DOMAIN_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_TIMEOUT_SECONDS = 45
_UNCONFIRMED = ("Outlook did not confirm submission. Check for an Outlook prompt, then check the Outbox and Sent Items "
                "before trying again.")
_OUTLOOK_ERRORS = {
    10: "Classic Outlook could not start. Open classic Outlook and verify its mail profile.",
    11: "Set up a mail account in classic Outlook before sharing by email.",
    12: "Outlook could not prepare the message. Check the recipient address and Outlook for prompts.",
    13: "Outlook could not attach the file. Check that the saved file is available and within your attachment limits.",
    14: _UNCONFIRMED,
}

_SEND_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$stage = 10
try {
    $data = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
    $outlook = New-Object -ComObject Outlook.Application
    $stage = 11
    if ($outlook.Session.Accounts.Count -lt 1) { exit 11 }
    $stage = 12
    $message = $outlook.CreateItem(0)
    [void]$message.Recipients.Add([string]$data.recipient)
    if ($message.Recipients.Count -ne 1 -or -not $message.Recipients.ResolveAll()) { exit 12 }
    $message.Subject = [string]$data.subject
    $message.Body = [string]$data.body
    $stage = 13
    [void]$message.Attachments.Add([string]$data.attachment, 1)
    $stage = 14
    $message.Send()
    [Console]::Out.WriteLine('submitted')
    exit 0
} catch {
    exit $stage
}
"""
_ENCODED_SEND_SCRIPT = b64encode(_SEND_SCRIPT.encode("utf-16-le")).decode("ascii")


def normalize_recipient(value: str) -> str:
    """@brief Validate one plain SMTP address for the Outlook recipient collection.
    @param value Address entered by the sender.
    @return Address with the domain normalized to lowercase ASCII and the mailbox preserved.
    """
    error = "Enter one email address in the form name@example.com."
    if not isinstance(value, str):
        raise ValueError(error)
    address = value.strip(" \t")
    mailbox, separator, domain = address.partition("@")
    if not separator or len(mailbox) > 64 or not _LOCAL_PART.fullmatch(mailbox):
        raise ValueError(error)
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError(error) from None
    labels = domain.split(".")
    if len(mailbox) + 1 + len(domain) > 254 or len(labels) < 2 or any(
        not _DOMAIN_LABEL.fullmatch(label) for label in labels
    ):
        raise ValueError(error)
    return f"{mailbox}@{domain}"


def _windows_powershell() -> Path:
    if sys.platform != "win32":
        raise RuntimeError("Sharing with classic Outlook is available on Windows.")
    windows = os.environ.get("SystemRoot")
    if windows:
        executable = Path(windows) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if executable.is_file():
            return executable
    raise RuntimeError("Windows PowerShell is unavailable. Use classic Outlook to send the attachment manually.")


def queue_outlook_attachment(recipient: str, attachment: str | Path, *, subject: str, body: str) -> None:
    """@brief Submit a message with one attachment to the default classic Outlook account.
    @param recipient Destination SMTP address explicitly entered by the sender.
    @param attachment Saved file to copy into the outgoing message.
    @param subject One-line message subject.
    @param body Plain-text message body.
    @return None once Outlook confirms submission. Delivery depends on the account's normal send/receive flow.
    """
    address = normalize_recipient(recipient)
    if not isinstance(subject, str) or not subject.strip() or any(character in subject for character in "\r\n\0"):
        raise ValueError("Enter a one-line subject for the Outlook message.")
    if not isinstance(body, str) or "\0" in body:
        raise ValueError("Enter plain text for the Outlook message.")
    try:
        path = Path(attachment).expanduser().resolve(strict=True)
        if not path.is_file():
            raise ValueError("The attachment is unavailable. Save the file before sharing it by email.")
    except (OSError, RuntimeError):
        raise ValueError("The attachment is unavailable. Save the file before sharing it by email.") from None

    command = [str(_windows_powershell()), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA",
               "-EncodedCommand", _ENCODED_SEND_SCRIPT]
    # ASCII JSON preserves Unicode paths and text without depending on the console code page.
    payload = json.dumps({"recipient": address, "attachment": str(path), "subject": subject, "body": body},
                         ensure_ascii=True).encode("ascii")
    try:
        completed = subprocess.run(command, input=payload, capture_output=True, check=False, timeout=_TIMEOUT_SECONDS,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError(_UNCONFIRMED) from None
    except OSError:
        raise RuntimeError("Could not open Windows PowerShell. Check the local Outlook and PowerShell installation.") from None
    if completed.returncode != 0:
        raise RuntimeError(_OUTLOOK_ERRORS.get(completed.returncode, _UNCONFIRMED))
    if completed.stdout.strip() != b"submitted":
        raise RuntimeError(_UNCONFIRMED)
