"""@brief Stream configured commands from the local Windows speech engine."""

from base64 import b64encode
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
from threading import Thread
from typing import Literal


_CAR_COMMANDS = {
    "forward": "forward", "go forward": "forward", "ahead": "forward",
    "reverse": "reverse", "back": "reverse", "backward": "reverse", "go back": "reverse",
    "left": "left", "turn left": "left", "right": "right", "turn right": "right",
    "stop": "stop", "halt": "stop",
}
_PUPPY_COMMANDS = {"puppy stop": "stop"}

_RECOGNIZER = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$engine = $null
$failure = 'Windows Speech Recognition is unavailable.'
try {
    Add-Type -AssemblyName System.Speech
    $preferred = [Globalization.CultureInfo]::CurrentUICulture.Name
    $english = @([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() |
        Where-Object { $_.Culture.TwoLetterISOLanguageName -eq 'en' })
    $language = $english | Where-Object { $_.Culture.Name -eq $preferred } | Select-Object -First 1
    if ($null -eq $language) { $language = $english | Select-Object -First 1 }
    $failure = 'Install an English speech language in Windows Settings to use voice controls.'
    if ($null -eq $language) { throw $failure }
    $engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine($language)
    $phrases = New-Object System.Speech.Recognition.Choices
    $phrases.Add([string[]]@(__PHRASES__))
    $builder = New-Object System.Speech.Recognition.GrammarBuilder
    $builder.Culture = $language.Culture
    $builder.Append($phrases)
    $grammar = New-Object System.Speech.Recognition.Grammar($builder)
    $engine.LoadGrammar($grammar)
    $failure = 'The default microphone could not be opened. Check the Windows microphone settings.'
    $engine.SetInputToDefaultAudioDevice()
    [Console]::WriteLine("ready`t$($language.Culture.Name)")
    $failure = 'The local speech recognizer stopped.'
    while ($true) {
        $result = $engine.Recognize([TimeSpan]::FromSeconds(1))
        if ($null -ne $result -and $result.Confidence -ge 0.65) {
            [Console]::WriteLine("phrase`t$($result.Text)")
        }
    }
} catch {
    [Console]::WriteLine("error`t$failure")
    exit 1
} finally {
    if ($null -ne $engine) { $engine.Dispose() }
}
"""


@dataclass(frozen=True, slots=True)
class SpeechEvent:
    """@brief A recognizer status or configured command.

    @param kind Ready, command, or error event.
    @param value Recognizer language, command value, or user-facing error text.
    """

    kind: Literal["ready", "command", "error"]
    value: str


def _windows_command(phrases: Sequence[str]) -> tuple[str, ...]:
    if sys.platform != "win32":
        raise RuntimeError("Voice control uses Windows Speech Recognition.")
    windows = os.environ.get("SystemRoot")
    executable = (Path(windows) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
                  if windows else None)
    if executable is None or not executable.is_file():
        raise RuntimeError("Windows PowerShell is unavailable for local speech recognition.")
    literals = ",".join("'" + phrase.replace("'", "''") + "'" for phrase in phrases)
    recognizer = _RECOGNIZER.replace("__PHRASES__", literals)
    encoded = b64encode(recognizer.encode("utf-16-le")).decode("ascii")
    return str(executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded


def _read_events(
    process: subprocess.Popen[str], events: SimpleQueue[SpeechEvent], phrases: Mapping[str, str],
) -> None:
    error_reported = False
    with process.stdout as stream:
        for row in stream:
            kind, _, value = row.rstrip("\r\n").partition("\t")
            if not value:
                continue
            if kind == "phrase":
                command = phrases.get(" ".join(value.casefold().split()))
                if command:
                    events.put(SpeechEvent("command", command))
            elif kind == "ready":
                events.put(SpeechEvent("ready", value))
            elif kind == "error":
                error_reported = True
                events.put(SpeechEvent("error", value))
    process.wait()
    if not error_reported:
        events.put(SpeechEvent("error", "The local speech recognizer stopped."))


class SpeechCommandInput:
    """@brief Run an offline command recognizer behind a non-blocking event boundary.

    @param phrases Mapping from spoken phrases to command values.
    @param command Optional alternate recognizer command using the same line protocol.
    The caller starts capture explicitly and consumes only recognized command text.
    """

    def __init__(self, phrases: Mapping[str, str], *, command: Sequence[str] | None = None):
        self._phrases = {" ".join(phrase.casefold().split()): value for phrase, value in phrases.items()}
        self._command = tuple(command) if command is not None else None
        self._process: subprocess.Popen[str] | None = None
        self._events: SimpleQueue[SpeechEvent] = SimpleQueue()

    @property
    def is_running(self) -> bool:
        """@brief Report whether the native recognition process is still active."""
        return self._process is not None and self._process.poll() is None

    def start(self) -> None:
        """@brief Start one recognizer process and drain its output off the UI thread."""
        if self.is_running:
            return
        command = self._command if self._command is not None else _windows_command(tuple(self._phrases))
        self._events = SimpleQueue()
        self._process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        Thread(target=_read_events, args=(self._process, self._events, self._phrases),
               name="simulab-voice", daemon=True).start()

    def poll(self) -> tuple[SpeechEvent, ...]:
        """@brief Return all available events without waiting for the next recognition."""
        pending = []
        while True:
            try:
                pending.append(self._events.get_nowait())
            except Empty:
                return tuple(pending)

    def stop(self) -> None:
        """@brief Release microphone ownership and discard late events from the old session."""
        process, self._process = self._process, None
        self._events = SimpleQueue()
        if process is not None and process.poll() is None:
            process.terminate()


class SpeechCarInput(SpeechCommandInput):
    """@brief Recognize spoken driving commands for the car demo.

    @param command Optional alternate recognizer command using the same line protocol.
    """

    def __init__(self, *, command: Sequence[str] | None = None):
        super().__init__(_CAR_COMMANDS, command=command)


class SpeechPuppyInput(SpeechCommandInput):
    """@brief Recognize the puppy's spoken stop command.

    @param command Optional alternate recognizer command using the same line protocol.
    """

    def __init__(self, *, command: Sequence[str] | None = None):
        super().__init__(_PUPPY_COMMANDS, command=command)
