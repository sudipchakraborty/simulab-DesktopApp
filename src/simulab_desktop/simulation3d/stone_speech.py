"""@brief Local microphone recognition of the stone door's Bengali commands."""

from collections import deque
from importlib.util import find_spec
from pathlib import Path
from queue import Empty, Full, Queue, SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unicodedata import category, normalize

from .speech import SpeechEvent
from .stone_speech_assets import prepared_stone_speech_model, stone_speech_model_directory


_OPEN_PHRASES = frozenset({
    "চিচিংফাঁক", "চিচিংফাক", "চিচিংফাঁখ", "চিচিংফাখ", "চিচিঙফাঁক", "চিচিঙফাক", "চিচিনফাঁক",
    "chichingfakh", "chichingfak", "chichingphak", "chichingphakh",
})
_CLOSE_PHRASES = frozenset({
    "চিচিংবন্ধ", "চিচিঙবন্ধ", "চিচিনবন্ধ", "চিচিংবন্দ", "চিচিংবাঁধ", "চিচিংবন্ধ্",
    "ছিচেইংবন্ধ", "সেইচেইংবন্ধ",
    "chichingbondh", "chichingbondg", "chichingbond", "chichingbandh", "chichingbondo",
})
_HOTWORDS = "চি চিং ফাঁক/চিচিং ফাঁক/চি চিং বন্ধ/চিচিং বন্ধ"
_SAMPLE_RATE = 16_000
_BLOCK_MILLISECONDS = 30
_VOICE_PACKAGES = ("numpy", "sherpa_onnx", "sounddevice", "webrtcvad")


def stone_door_command(transcript: str) -> str | None:
    """@brief Interpret a complete Bengali or transliterated door phrase.

    @param transcript Local recognizer text for one spoken phrase.
    @return The open or close command when the entire normalized phrase matches.
    """
    spoken = normalize("NFKC", transcript.casefold())
    phrase = "".join(letter for letter in spoken if category(letter)[0] in "LMN")
    if phrase in _OPEN_PHRASES:
        return "open"
    if phrase in _CLOSE_PHRASES:
        return "close"
    return None


class _PhraseBuffer:
    """@brief Collect one bounded utterance from microphone activity frames."""

    def __init__(self):
        self._leading = deque(maxlen=7)
        self._frames = []
        self._spoken_frames = 0
        self._quiet_frames = 0

    def receive(self, frame: bytes, voiced: bool) -> bytes | None:
        if not self._frames:
            self._leading.append(frame)
            if voiced:
                self._frames = list(self._leading)
                self._leading.clear()
                self._spoken_frames = 1
            return None

        self._frames.append(frame)
        if voiced:
            self._spoken_frames += 1
            self._quiet_frames = 0
        else:
            self._quiet_frames += 1
        if self._quiet_frames < 18 and len(self._frames) < 145:
            return None

        audio = b"".join(self._frames) if self._spoken_frames >= 6 else None
        self._leading.extend(self._frames[-self._leading.maxlen:])
        self._frames.clear()
        self._spoken_frames = self._quiet_frames = 0
        return audio


def _open_recognizer(sherpa_onnx, directory: Path):
    # The upstream vocabulary uses tabs and contains a carriage-return token.
    # Sherpa reads a space-separated hotword vocabulary when constructing the recognizer.
    source_lines = (directory / "unigram_500.vocab").read_bytes().split(b"\n")
    normalized = b"\n".join(line.replace(b"\t", b" ") for line in source_lines if b"\r" not in line)
    with TemporaryDirectory(prefix="simulab-bengali-") as temporary:
        vocabulary = Path(temporary) / "vocabulary.txt"
        vocabulary.write_bytes(normalized)
        return sherpa_onnx.OnlineRecognizer.from_transducer(
            encoder=str(directory / "encoder.onnx"), decoder=str(directory / "decoder.onnx"),
            joiner=str(directory / "joiner.onnx"), tokens=str(directory / "tokens.txt"),
            model_type="zipformer2", provider="cpu", num_threads=2, sample_rate=_SAMPLE_RATE,
            decoding_method="modified_beam_search", max_active_paths=16, enable_endpoint_detection=False,
            modeling_unit="bpe", bpe_vocab=str(vocabulary), hotwords_score=.7,
        )


def _decode_command(recognizer, samples, sample_rate: int = _SAMPLE_RATE) -> str | None:
    stream = recognizer.create_stream(_HOTWORDS)
    stream.accept_waveform(sample_rate, samples)
    stream.accept_waveform(sample_rate, [0.] * (sample_rate // 4))
    stream.input_finished()
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    return stone_door_command(recognizer.get_result(stream))


def _capture_rate(sounddevice, device) -> int:
    # Both the speech model and VAD accept these native input rates.
    for rate in (_SAMPLE_RATE, 48_000, 32_000, 8_000):
        try:
            sounddevice.check_input_settings(device=device, samplerate=rate, channels=1, dtype="int16")
        except sounddevice.PortAudioError:
            continue
        return rate
    raise RuntimeError("The default microphone could not be opened at a supported speech sample rate.")


def _listen_for_commands(directory: Path, device, stopped: Event, events: SimpleQueue[SpeechEvent]) -> None:
    try:
        import numpy as np
        import sherpa_onnx
        import sounddevice as sd
        import webrtcvad

        recognizer = _open_recognizer(sherpa_onnx, prepared_stone_speech_model(directory))
        if stopped.is_set():
            return
        frames: Queue[bytes] = Queue(maxsize=100)
        voice = webrtcvad.Vad(2)
        phrase = _PhraseBuffer()
        sample_rate = _capture_rate(sd, device)
        block_samples = sample_rate * _BLOCK_MILLISECONDS // 1000

        def capture(data, _frames, _clock, _status):
            if stopped.is_set():
                raise sd.CallbackStop
            try:
                frames.put_nowait(bytes(data))
            except Full:
                pass

        with sd.RawInputStream(samplerate=sample_rate, blocksize=block_samples, channels=1,
                               dtype="int16", callback=capture, device=device) as microphone:
            if not stopped.is_set():
                events.put(SpeechEvent("ready", "bn"))
            while not stopped.is_set():
                try:
                    frame = frames.get(timeout=.1)
                except Empty:
                    if not stopped.is_set() and not microphone.active:
                        raise RuntimeError("The microphone stopped receiving sound.")
                    continue
                voiced = voice.is_speech(frame, sample_rate)
                audio = phrase.receive(frame, voiced)
                if audio is not None and not stopped.is_set():
                    samples = np.frombuffer(audio, dtype="<i2").astype(np.float32) / 32768.
                    command = _decode_command(recognizer, samples, sample_rate)
                    if command is not None and not stopped.is_set():
                        events.put(SpeechEvent("command", command))
    except Exception as error:
        if not stopped.is_set():
            events.put(SpeechEvent("error", f"Bengali voice could not continue. {error}"))


class SpeechStoneDoorInput:
    """@brief Stream recognized stone door commands from the local microphone.

    @param model_directory Optional directory of the verified Bengali voice assets.
    @param device Optional PortAudio input device. Defaults to the active system microphone.
    """

    def __init__(self, *, model_directory: Path | None = None, device: int | str | None = None):
        self._directory = Path(model_directory) if model_directory is not None else None
        self._device = device
        self._thread: Thread | None = None
        self._stopped = Event()
        self._events: SimpleQueue[SpeechEvent] = SimpleQueue()

    @property
    def is_running(self) -> bool:
        """@brief Report whether the current recognition session is running."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """@brief Begin a fresh local microphone session off the UI thread."""
        if self.is_running:
            return
        if any(find_spec(package) is None for package in _VOICE_PACKAGES):
            raise RuntimeError("Install the Bengali voice runtime with Setup.ps1 -BengaliVoice.")
        directory = self._directory if self._directory is not None else stone_speech_model_directory()
        self._events = SimpleQueue()
        self._stopped = Event()
        self._thread = Thread(target=_listen_for_commands, args=(directory, self._device, self._stopped, self._events),
                              name="simulab-bengali-voice", daemon=True)
        self._thread.start()

    def poll(self) -> tuple[SpeechEvent, ...]:
        """@brief Drain pending recognition events without waiting for microphone input."""
        pending = []
        while True:
            try:
                pending.append(self._events.get_nowait())
            except Empty:
                return tuple(pending)

    def stop(self) -> None:
        """@brief Stop microphone input and discard pending events from the old session."""
        self._stopped.set()
        self._thread = None
        self._events = SimpleQueue()
