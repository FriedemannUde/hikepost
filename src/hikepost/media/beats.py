"""Beats and bar starts of a song, measured from its audio, for cutting a reel to the music.

Onsets are peaks of spectral flux, which also catches soft piano and string attacks. Beats
follow the onsets by dynamic programming around the dominant tempo, so they keep up with
rubato. A bar starts where the harmony changes most often: the beat phase whose chroma
differs most from the beat before.
"""

import math
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 44100
# A short window keeps beat times within a few milliseconds of the attack.
FRAME = 1024
HOP = 128
MIN_BPM, MAX_BPM = 50.0, 200.0
# How strongly beat spacing is held to the tempo; higher follows the tempo more rigidly.
TEMPO_TIGHTNESS = 100.0
CHROMA_LOW_HZ, CHROMA_HIGH_HZ = 60.0, 2000.0


@dataclass(frozen=True, slots=True)
class Beat:
    seconds: float
    strength: float
    bar_start: bool


@dataclass(frozen=True, slots=True)
class BeatAnalysis:
    bpm: float
    beats: list[Beat]


def analyse_beats(audio: np.ndarray, beats_per_bar: int = 4) -> BeatAnalysis:
    """Beats of mono float audio at SAMPLE_RATE."""
    envelope = _onset_envelope(audio)
    period = _beat_period(envelope)
    indices = _track_beats(envelope, period)
    times = (indices * HOP + FRAME / 2) / SAMPLE_RATE
    bar_phase = _bar_phase(audio, times, beats_per_bar)
    beats = [
        Beat(
            seconds=round(float(time), 4),
            strength=round(float(envelope[index]), 2),
            bar_start=(position - bar_phase) % beats_per_bar == 0,
        )
        for position, (index, time) in enumerate(zip(indices, times, strict=True))
    ]
    return BeatAnalysis(bpm=round(60 * SAMPLE_RATE / (period * HOP), 1), beats=beats)


def cut_frame(seconds: float, fps: int) -> int:
    """The last frame that starts at or before a beat.

    A picture that changes after the sound is noticed sooner than one that changes before it
    (ITU-R BT.1359: about 45 ms against 125 ms), so a cut never lands after its beat.
    """
    return math.floor(seconds * fps + 1e-6)


def _onset_envelope(audio: np.ndarray) -> np.ndarray:
    count = 1 + (len(audio) - FRAME) // HOP
    if count < 2:
        raise ValueError("Audio is too short to find beats")
    frames = np.lib.stride_tricks.sliding_window_view(audio, FRAME)[::HOP][:count]
    magnitude = np.log1p(100 * np.abs(np.fft.rfft(frames * np.hanning(FRAME), axis=1)))
    flux = np.maximum(np.diff(magnitude, axis=0), 0).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    normalized: np.ndarray = (flux - flux.mean()) / (flux.std() + 1e-9)
    return normalized


def _beat_period(envelope: np.ndarray) -> int:
    """Beat length in envelope frames: the strongest autocorrelation lag in the tempo range."""
    centred = np.maximum(envelope, 0) - np.maximum(envelope, 0).mean()
    correlation = np.correlate(centred, centred, "full")[len(centred) - 1 :]
    frames_per_second = SAMPLE_RATE / HOP
    lags = np.arange(len(correlation))
    usable = (lags >= frames_per_second * 60 / MAX_BPM) & (lags <= frames_per_second * 60 / MIN_BPM)
    if not usable.any():
        raise ValueError("Audio is too short to find a tempo")
    # Favour tempos near 110 BPM, so a strong half or double tempo does not win by a hair.
    bpm = 60 * frames_per_second / np.maximum(lags, 1)
    weight = np.exp(-0.5 * (np.log2(bpm / 110) / 1.0) ** 2)
    return int(lags[usable][np.argmax((correlation * weight)[usable])])


def _track_beats(envelope: np.ndarray, period: int) -> np.ndarray:
    """Ellis' dynamic programming: onset strength minus a penalty for off-tempo spacing."""
    score = envelope.copy()
    previous = np.full(len(envelope), -1)
    offsets = np.arange(-2 * period, -period // 2 + 1)
    penalty = -TEMPO_TIGHTNESS * np.log(-offsets / period) ** 2
    for index in range(len(envelope)):
        candidates = index + offsets
        valid = candidates >= 0
        if not valid.any():
            continue
        totals = score[candidates[valid]] + penalty[valid]
        best = int(np.argmax(totals))
        if totals[best] > 0:
            score[index] += totals[best]
            previous[index] = candidates[valid][best]
    # End on the best-scoring beat in the last period, then follow it back.
    tail = len(envelope) - period
    index = tail + int(np.argmax(score[tail:])) if tail > 0 else int(np.argmax(score))
    beats = [index]
    while previous[index] >= 0:
        index = previous[index]
        beats.append(index)
    return np.array(beats[::-1])


def _bar_phase(audio: np.ndarray, times: np.ndarray, beats_per_bar: int) -> int:
    if len(times) < 2 * beats_per_bar:
        return 0
    chroma = [
        _chroma(audio[int(start * SAMPLE_RATE) : int(end * SAMPLE_RATE)])
        for start, end in zip(times[:-1], times[1:], strict=True)
    ]
    change = [0.0] + [1 - float(np.dot(a, b)) for a, b in zip(chroma[:-1], chroma[1:], strict=True)]
    means = [float(np.mean(change[phase::beats_per_bar])) for phase in range(beats_per_bar)]
    return int(np.argmax(means))


def _chroma(segment: np.ndarray) -> np.ndarray:
    spectrum = np.abs(np.fft.rfft(segment * np.hanning(len(segment)))) ** 2
    frequencies = np.fft.rfftfreq(len(segment), 1 / SAMPLE_RATE)
    band = (frequencies > CHROMA_LOW_HZ) & (frequencies < CHROMA_HIGH_HZ)
    pitch_classes = np.round(12 * np.log2(frequencies[band] / 440)).astype(int) % 12
    chroma = np.zeros(12)
    np.add.at(chroma, pitch_classes, spectrum[band])
    normalized: np.ndarray = chroma / (np.linalg.norm(chroma) + 1e-9)
    return normalized
