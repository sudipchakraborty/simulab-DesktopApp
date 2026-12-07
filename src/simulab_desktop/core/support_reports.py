"""@brief Assemble a local support report with explicitly selected attachments."""

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile


def save_support_report(directory, *, subject, description, attachments=(), app_version="") -> Path:
    """@brief Save an atomic ZIP bundle that can be shared with a support recipient.
    @param directory Local folder in which to save submitted reports.
    @param subject Short report title.
    @param description User-supplied report details.
    @param attachments Paths to files explicitly chosen by the user.
    @param app_version Version of the submitting application.
    @return Path to the completed report bundle.
    """
    subject = subject.strip()
    if not subject:
        raise ValueError("Enter a report subject.")
    directory = Path(directory)
    sources = [Path(path) for path in attachments]
    for path in sources:
        if not path.is_file():
            raise OSError(f"Attachment is unavailable: {path.name}")
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc)
    destination = directory / f"support-{timestamp:%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.zip"
    names = []
    for index, path in enumerate(sources, 1):
        name = path.name.replace("\\", "_")
        names.append(f"attachments/{index:02d}-{name}")
    report = {
        "subject": subject,
        "description": description.strip(),
        "version": app_version,
        "createdUtc": timestamp.isoformat(),
        "attachments": names,
    }
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".support-", suffix=".zip", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("report.json", json.dumps(report, indent=2, ensure_ascii=False) + "\n")
            for source, name in zip(sources, names):
                archive.write(source, name)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination
