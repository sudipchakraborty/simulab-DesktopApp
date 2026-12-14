"""Check the classic Outlook subprocess contract without opening Outlook or sending mail."""

from base64 import b64decode
import json
from pathlib import Path
import subprocess

import pytest

from simulab_desktop.services import outlook_mail


@pytest.mark.parametrize(("entered", "expected"), (
    (" Sender.Name+library@Example.INVALID ", "Sender.Name+library@example.invalid"),
    ("someone@bücher.invalid", "someone@xn--bcher-kva.invalid"),
))
def test_normalize_recipient_accepts_one_literal_address(entered, expected):
    assert outlook_mail.normalize_recipient(entered) == expected


@pytest.mark.parametrize("entered", (
    "", "Contact <one@example.invalid>", "one@example.invalid;two@example.invalid",
    "one@example.invalid,two@example.invalid", "one@example.invalid\r\nBcc: two@example.invalid",
    "one@example.invalid\n", "one..two@example.invalid", "one@-example.invalid", "one@localhost",
))
def test_normalize_recipient_rejects_display_names_lists_and_invalid_addresses(entered):
    with pytest.raises(ValueError, match="Enter one email address"):
        outlook_mail.normalize_recipient(entered)


def test_classic_outlook_attachment_uses_one_static_command_and_ascii_json(tmp_path, monkeypatch):
    executable = Path("test-powershell.exe")
    monkeypatch.setattr(outlook_mail, "_windows_powershell", lambda: executable)
    attachment = tmp_path / "O'Neil library 日.zip"
    attachment.write_bytes(b"test ZIP bytes")
    recipient = " Sender.Name+library@Example.INVALID "
    subject = "Shared library — $env:SAMPLE_SECRET"
    body = "Saved symbol data\nApostrophe ' and café\n"
    calls = []

    def fake_run(command, **options):
        calls.append((command, options))
        return subprocess.CompletedProcess(command, 0, stdout=b"submitted\r\n", stderr=b"")

    monkeypatch.setattr(outlook_mail.subprocess, "run", fake_run)
    assert outlook_mail.queue_outlook_attachment(recipient, attachment, subject=subject, body=body) is None

    (command, options), = calls
    assert command[:7] == [str(executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-STA",
                           "-EncodedCommand", outlook_mail._ENCODED_SEND_SCRIPT]
    script = b64decode(command[-1]).decode("utf-16-le")
    assert 'New-Object -ComObject Outlook.Application' in script
    assert '.Recipients.Add([string]$data.recipient)' in script
    assert '.Attachments.Add([string]$data.attachment, 1)' in script
    assert script.count("$message.Send()") == 1
    assert script.index("$message.Send()") < script.index("WriteLine('submitted')")
    for private in ("Sender.Name+library", str(attachment), subject, body, "SAMPLE_SECRET"):
        assert private not in script
        assert not any(private in argument for argument in command[:-1])
    assert options["capture_output"] and 0 < options["timeout"] <= 60 and not options.get("shell")
    assert options["input"].isascii()
    assert json.loads(options["input"]) == {"recipient": "Sender.Name+library@example.invalid",
                                            "subject": subject, "body": body,
                                            "attachment": str(attachment.resolve())}


@pytest.mark.parametrize(("returncode", "stdout", "expected"), (
    (10, b"", "Classic Outlook could not start"),
    (11, b"", "Set up a mail account"),
    (12, b"", "could not prepare the message"),
    (13, b"", "could not attach the file"),
    (14, b"", "check the Outbox and Sent Items"),
    (0, b"", "check the Outbox and Sent Items"),
))
def test_outlook_errors_explain_the_next_step_without_leaking_process_output(
    returncode, stdout, expected, tmp_path, monkeypatch,
):
    attachment = tmp_path / "local.zip"
    attachment.touch()
    monkeypatch.setattr(outlook_mail, "_windows_powershell", lambda: Path("test-powershell.exe"))
    monkeypatch.setattr(outlook_mail.subprocess, "run", lambda command, **options: subprocess.CompletedProcess(
        command, returncode, stdout=stdout, stderr=b"private subject and recipient may appear here",
    ))

    with pytest.raises(RuntimeError, match=expected) as error:
        outlook_mail.queue_outlook_attachment("sender@example.invalid", attachment, subject="Library ZIP", body="")

    assert "private subject" not in str(error.value)


def test_outlook_timeout_does_not_attempt_to_send_twice(tmp_path, monkeypatch):
    attachment = tmp_path / "local.zip"
    attachment.touch()
    calls = []
    monkeypatch.setattr(outlook_mail, "_windows_powershell", lambda: Path("test-powershell.exe"))

    def time_out(command, **options):
        calls.append(command)
        raise subprocess.TimeoutExpired(command, options["timeout"])

    monkeypatch.setattr(outlook_mail.subprocess, "run", time_out)
    with pytest.raises(RuntimeError, match="check the Outbox and Sent Items"):
        outlook_mail.queue_outlook_attachment("sender@example.invalid", attachment, subject="Library ZIP", body="")
    assert len(calls) == 1


def test_missing_attachment_does_not_start_outlook(tmp_path, monkeypatch):
    def unexpected_outlook_lookup():
        pytest.fail("Outlook should require a saved attachment")

    monkeypatch.setattr(outlook_mail, "_windows_powershell", unexpected_outlook_lookup)
    with pytest.raises(ValueError, match="The attachment is unavailable"):
        outlook_mail.queue_outlook_attachment("sender@example.invalid", tmp_path / "absent.zip",
                                              subject="Library ZIP", body="")
