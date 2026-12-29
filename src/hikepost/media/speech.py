"""Words spoken or sung in a recording, recognised on this computer."""

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000
MODEL = "Systran/faster-whisper-small"
MODEL_REVISION = "536b0662742c02347bc0e980a01041f333bce120"
MODEL_FILE = "model.bin"
CPU_THREADS = 4
MIN_SECONDS = 0.5
# An unsure guess is mostly wrong; then the likelier of these is taken.
USUAL_LANGUAGES = ("de", "en")
MIN_LANGUAGE_PROBABILITY = 0.5
# Over music alone the model invents text, with low or repetitive confidence.
MIN_WORD_PROBABILITY = 0.35
MIN_SURE_WORDS = 0.6
MAX_NO_SPEECH = 0.6
MIN_LOG_PROBABILITY = -1.0
MAX_COMPRESSION = 2.4


@dataclass(frozen=True, slots=True)
class Word:
    seconds: float
    text: str


def model_is_loaded(directory: Path) -> bool:
    return (directory / MODEL_FILE).is_file()


def recognise_words(audio: np.ndarray, directory: Path) -> list[Word]:
    """Words of mono float audio at SAMPLE_RATE, without passages the model is unsure about.

    The model is downloaded into `directory` once; the audio stays on this computer.
    """
    if len(audio) < MIN_SECONDS * SAMPLE_RATE or not audio.any():
        return []
    # Importing takes a second, which commands that hear nothing should not pay.
    import ctranslate2  # type: ignore[import-untyped]
    from faster_whisper import WhisperModel, download_model  # type: ignore[import-untyped]

    ctranslate2.set_log_level(logging.ERROR)
    if not model_is_loaded(directory):
        download_model(MODEL, output_dir=str(directory), revision=MODEL_REVISION)
    model = WhisperModel(str(directory), device="cpu", compute_type="int8", cpu_threads=CPU_THREADS)
    language, probability, languages = model.detect_language(audio)
    if probability < MIN_LANGUAGE_PROBABILITY:
        likelihood = dict(languages)
        language = max(USUAL_LANGUAGES, key=lambda name: likelihood[name])
    # Temperature 0 skips retries whose text is dropped below anyway. The library's voice filter
    # stays off: its onnxruntime sends telemetry.
    segments, _ = model.transcribe(
        audio,
        language=language,
        temperature=0.0,
        vad_filter=False,
        word_timestamps=True,
        condition_on_previous_text=False,
    )
    words: list[Word] = []
    for segment in segments:
        sure = [word for word in segment.words if word.probability > MIN_WORD_PROBABILITY]
        if (
            segment.no_speech_prob <= MAX_NO_SPEECH
            and segment.avg_logprob >= MIN_LOG_PROBABILITY
            and segment.compression_ratio <= MAX_COMPRESSION
            and len(sure) >= MIN_SURE_WORDS * len(segment.words)
        ):
            words += [Word(float(word.start), word.word.strip()) for word in sure]
    return words
