"""@brief Offline lexical completion for portable Arduino and C/C++ source."""

from __future__ import annotations

from collections.abc import Iterable
import re


CPP_KEYWORDS = frozenset("""
alignas alignof auto bool break case catch char class const constexpr continue default
delete do double else enum explicit extern false float for friend goto if inline int
long namespace new noexcept nullptr operator private protected public return short
signed sizeof static static_assert struct switch template this throw true try typedef
typename union unsigned using virtual void volatile while uint8_t uint16_t uint32_t
uint64_t int8_t int16_t int32_t int64_t size_t include define ifdef ifndef endif
""".split())

ARDUINO_SYMBOLS = frozenset("""
A0 A1 A2 A3 A4 A5 CHANGE FALLING HIGH INPUT INPUT_PULLUP LED_BUILTIN LOW OUTPUT
RISING SPI Serial Wire analogRead analogReadResolution analogReference analogWrite
attachInterrupt constrain delay delayMicroseconds detachInterrupt digitalPinToInterrupt
digitalRead digitalWrite interrupts loop map micros millis noInterrupts noTone pinMode
pulseIn random randomSeed setup shiftIn shiftOut tone
""".split())

_ARDUINO_MEMBERS = {
    "Serial": frozenset("available availableForWrite begin end find flush parseFloat parseInt peek print println read readBytes readString setTimeout write".split()),
    "Wire": frozenset("available begin beginTransmission end endTransmission onReceive onRequest peek read requestFrom setClock write".split()),
    "SPI": frozenset("begin beginTransaction end endTransaction transfer transfer16".split()),
}

_NON_CODE = r"""/\*.*?(?:\*/|\Z)|//[^\n]*|"(?:\\.|[^"\\\n])*(?:"|\Z)|'(?:\\.|[^'\\\n])*(?:'|\Z)"""
_TOKEN = re.compile(_NON_CODE + r"|(?P<identifier>[A-Za-z_][A-Za-z_0-9]*)", re.DOTALL)
_CONTEXT = re.compile(r"(?:(?P<receiver>[A-Za-z_][A-Za-z_0-9]*)\s*(?:\.|->|::)\s*)?(?P<prefix>[A-Za-z_][A-Za-z_0-9]*)?\Z")
_QUOTED_OR_COMMENT = re.compile(_NON_CODE)


def source_identifiers(text: str) -> frozenset[str]:
    """@brief Collect C/C++ word tokens outside comments and string literals.
    @param text Project source text.
    @return Identifiers available to the completion popup.
    """
    return frozenset(match["identifier"] for match in _TOKEN.finditer(text) if match["identifier"])


def completion_context(line: str) -> tuple[str, str] | None:
    """@brief Read an optional member receiver and identifier prefix from a line.
    @param line Source before the caret on the current line.
    @return Receiver and prefix, or None inside comments, quotes or long lines.
    """
    if len(line) > 1024:
        return None
    if any(token.end() == len(line) for token in _QUOTED_OR_COMMENT.finditer(line)):
        return None
    tail = _CONTEXT.search(line)
    return tail["receiver"] or "", tail["prefix"] or ""


def completion_matches(receiver: str, prefix: str, symbols: Iterable[str]) -> list[str]:
    """@brief Generate bounded, case-sensitive suggestions from known local tokens.
    @param receiver Member-access receiver, or empty text for an unqualified identifier.
    @param prefix Identifier text already entered.
    @param symbols Identifiers indexed from the open project.
    @return Up to 60 matching choices ordered by name.
    """
    candidates = _ARDUINO_MEMBERS.get(receiver, frozenset()) if receiver else CPP_KEYWORDS.union(ARDUINO_SYMBOLS, symbols)
    return sorted(word for word in candidates if word.startswith(prefix) and word != prefix)[:60]
