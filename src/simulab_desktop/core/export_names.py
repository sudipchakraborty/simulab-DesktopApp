"""@brief Format local schematic export filenames independently of the Qt UI."""

from collections.abc import Mapping
import datetime
import re


EXPORT_NAME_PRESETS = {
    "project_date": "{project}_{ddmmyy}",
    "date_project": "{ddmmyy}_{project}",
}
DEFAULT_EXPORT_NAME_PRESET = "project_date"

_TOKEN = re.compile(r"\{(?:project|ddmmyy|yyyymmdd|yyyy|mm|dd)\}")
_INVALID_CHARACTER = re.compile(r'[<>:"/\\|?*\x00-\x1f\ud800-\udfff]')
_DEVICE_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³])", re.IGNORECASE)
_MAX_STEM_BYTES = 240  # Leave room for the extension and a Windows device-name prefix.


def validate_export_pattern(pattern: object) -> str:
    """@brief Validate and trim a schematic export filename pattern.
    @param pattern User text containing a filename's literal text and supported tokens.
    @return Validated pattern suitable for storing in system settings.
    @throws ValueError if the pattern is empty or contains invalid text or fields.
    """
    if not isinstance(pattern, str) or not pattern.strip().strip(" ."):
        raise ValueError("Enter an export filename pattern.")
    pattern = pattern.strip()
    if _INVALID_CHARACTER.search(pattern):
        raise ValueError("Use filename characters in the pattern. Choose the folder when exporting.")
    literal_text = _TOKEN.sub("", pattern)
    if "{" in literal_text or "}" in literal_text:
        raise ValueError("Use only the listed tokens in braces.")
    return pattern


def export_name_preferences(settings: Mapping[str, object]) -> tuple[str, str]:
    """@brief Load the saved choice and custom pattern with portable defaults.
    @param settings SimuLab's persisted system settings.
    @return A recognized preset or custom choice and a valid custom pattern.
    """
    preset = settings.get("exportNamePreset")
    if not isinstance(preset, str) or (preset not in EXPORT_NAME_PRESETS and preset != "custom"):
        preset = DEFAULT_EXPORT_NAME_PRESET
    try:
        pattern = validate_export_pattern(settings.get("exportNamePattern"))
    except ValueError:
        pattern = EXPORT_NAME_PRESETS[DEFAULT_EXPORT_NAME_PRESET]
    return preset, pattern


def _shorten(text: str, maximum: int) -> str:
    return text.encode("utf-8")[:maximum].decode("utf-8", errors="ignore")


def export_file_stem(project: str, pattern: str, date: datetime.date | None = None) -> str:
    """@brief Render a safe filename suggestion for a schematic export.
    @param project Project title as shown in SimuLab.
    @param pattern Valid filename pattern or one of the built-in preset templates.
    @param date Optional date to substitute. Omit to use the computer's local date.
    @return Filename stem ready for the selected extension.
    """
    pattern = validate_export_pattern(pattern)
    date = date or datetime.date.today()
    year, month, day = f"{date.year:04d}", f"{date.month:02d}", f"{date.day:02d}"
    tokens = {
        "project": "",
        "ddmmyy": day + month + year[-2:],
        "yyyymmdd": year + month + day,
        "yyyy": year,
        "mm": month,
        "dd": day,
    }
    project_fields = pattern.count("{project}")
    if project_fields:
        title = _INVALID_CHARACTER.sub("_", project).strip(" .") or "Untitled"
        available = max(0, _MAX_STEM_BYTES - len(pattern.format_map(tokens).encode("utf-8")))
        tokens["project"] = _shorten(title, available // project_fields)
    stem = _shorten(pattern.format_map(tokens), _MAX_STEM_BYTES).rstrip(" .") or "Untitled"
    if _DEVICE_NAME.fullmatch(stem.partition(".")[0].rstrip(" ")):
        stem = "_" + _shorten(stem, _MAX_STEM_BYTES - 1).rstrip(" .")
    return stem
