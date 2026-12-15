"""@brief Provision the pinned Bengali Zipformer model outside the app package."""

from hashlib import file_digest, sha256
from pathlib import Path
from shutil import copyfileobj
from tarfile import TarError, open as open_tar
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from ..core.local_files import file_write_lock
from ..paths import data_directory


# Sherpa-ONNX's release of the Bengali streaming Vosk model, published under Apache-2.0.
_MODEL_NAME = "sherpa-onnx-streaming-zipformer-bn-vosk-2026-02-09"
_MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{_MODEL_NAME}.tar.bz2"
_ARCHIVE_SIZE = 87_289_525
_ARCHIVE_DIGEST = "1bc89d81ee33ba7ddef8454736aeeb55e3cc1593274272485c6da342202b4b18"
_MODEL_FILES = {
    "encoder.onnx": (90994145, "779f2412d6fa56f76be9fe71349cdf3edd10434ae9b1fc5e49834fb904320516"),
    "decoder.onnx": (2093080, "fc03e8ca154593b95748198a56de115d4e6048d97c41692f93dfefb05f3693b4"),
    "joiner.onnx": (1026462, "1df7319f4f9c36d7130cacaf629e1d52e904070e7a14bca9d4f209edeb162da6"),
    "tokens.txt": (6252, "6f3a4d64d7da07e7dd7f3fd679e07607be3ec149d1b807726dbb8bbcc80a9fe1"),
    "unigram_500.vocab": (8780, "b580649f4edb7f23581a0531db5c95eebf82c7185eabcf3e1f8439204577ad5f"),
}
_BLOCK_BYTES = 1024 * 1024


def stone_speech_model_directory(profile: Path | None = None) -> Path:
    """@brief Locate the offline Bengali speech model in a writable desktop profile.

    @param profile Optional app data root.
    @return Directory containing one pinned Bengali recognition model.
    """
    return data_directory(profile) / "3d-input" / "speech" / "zipformer-bn"


def _verified(path: Path, size: int, digest: str) -> bool:
    try:
        if path.stat().st_size != size:
            return False
        with path.open("rb") as stream:
            return file_digest(stream, "sha256").hexdigest() == digest
    except OSError:
        return False


def prepared_stone_speech_model(directory: Path) -> Path:
    """@brief Require checksum-verified local model files without accessing the network."""
    directory = Path(directory)
    if any(not _verified(directory / name, size, digest) for name, (size, digest) in _MODEL_FILES.items()):
        raise RuntimeError("The Bengali speech model is missing or damaged. Run Setup.ps1 -BengaliVoice.")
    return directory


def _download_archive(archive: Path) -> None:
    request = Request(_MODEL_URL, headers={"User-Agent": "SimuLab Desktop"})
    checksum = sha256()
    with urlopen(request, timeout=45) as response, archive.open("wb") as output:
        size_written = 0
        while block := response.read(min(_BLOCK_BYTES, _ARCHIVE_SIZE + 1 - size_written)):
            checksum.update(block)
            output.write(block)
            size_written += len(block)
    if size_written != _ARCHIVE_SIZE or checksum.hexdigest() != _ARCHIVE_DIGEST:
        raise ValueError("The downloaded bytes did not match the pinned archive checksum.")


def _extract_model(archive: Path, staging: Path) -> None:
    with open_tar(archive, mode="r|bz2") as model:
        for member in model:
            folder, _, filename = member.name.rpartition("/")
            if folder != _MODEL_NAME or filename not in _MODEL_FILES:
                continue
            size, digest = _MODEL_FILES[filename]
            if not member.isfile() or member.size != size:
                raise ValueError(f"Invalid model entry {filename}.")
            with model.extractfile(member) as data, (staging / filename).open("wb") as output:
                copyfileobj(data, output, length=_BLOCK_BYTES)
            if not _verified(staging / filename, size, digest):
                raise ValueError(f"Invalid model checksum for {filename}.")
    prepared_stone_speech_model(staging)


def prepare_stone_speech_model(directory: Path | None = None) -> Path:
    """@brief Prepare the local model during explicit Bengali voice setup.

    @param directory Optional caller-owned model directory.
    @return Directory containing the complete, verified local model.
    """
    directory = stone_speech_model_directory() if directory is None else Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with file_write_lock(directory / "encoder.onnx", namespace="bengali-speech",
                         conflict_message="Bengali voice setup is already running."):
        try:
            return prepared_stone_speech_model(directory)
        except RuntimeError:
            pass
        try:
            with TemporaryDirectory(dir=directory) as temporary:
                staging = Path(temporary)
                archive = staging / "model.tar.bz2"
                print(f"Downloading the Bengali speech model ({_ARCHIVE_SIZE / 1_000_000:.1f} MB)", flush=True)
                _download_archive(archive)
                _extract_model(archive, staging)
                for name in _MODEL_FILES:
                    (staging / name).replace(directory / name)
        except (OSError, TarError, ValueError) as error:
            raise RuntimeError(f"Could not prepare the Bengali speech model. {error}") from error
        return directory
