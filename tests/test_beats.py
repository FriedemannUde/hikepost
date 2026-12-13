"""Cuts land on these beats, so their timing and bar starts are tested on synthetic music."""

import numpy as np

from hikepost.media.beats import SAMPLE_RATE, analyse_beats

BPM = 96.0
FIRST_BEAT = 0.25
# A, D, E and A major triads (Hz), one per bar of four beats.
CHORDS = [
    (220.0, 277.2, 329.6),
    (293.7, 370.0, 440.0),
    (329.6, 415.3, 493.9),
    (220.0, 277.2, 329.6),
]


def _music(bars: int, pickup_beats: int) -> np.ndarray:
    """Plucked chords on every beat; the chord changes every bar, after a pickup."""
    beat = 60 / BPM
    length = FIRST_BEAT + (pickup_beats + 4 * bars + 1) * beat
    audio = np.zeros(int(length * SAMPLE_RATE))
    note = np.arange(int(beat * SAMPLE_RATE)) / SAMPLE_RATE
    decay = np.exp(-note * 6)
    for index in range(pickup_beats + 4 * bars):
        bar = max(index - pickup_beats, -1) // 4
        chord = CHORDS[bar % len(CHORDS)] if bar >= 0 else CHORDS[-1]
        tone = sum(np.sin(2 * np.pi * frequency * note) for frequency in chord) * decay
        start = int((FIRST_BEAT + index * beat) * SAMPLE_RATE)
        audio[start : start + len(tone)] += tone / 3
    return audio.astype(np.float32)


def test_finds_beats_tempo_and_bar_starts() -> None:
    pickup = 1
    analysis = analyse_beats(_music(bars=5, pickup_beats=pickup))
    beat = 60 / BPM
    expected = FIRST_BEAT + np.arange(pickup + 20) * beat
    found = np.array([found.seconds for found in analysis.beats])
    assert abs(analysis.bpm - BPM) < 1.5
    # Every played beat is found within 15 ms, half a frame at 30 fps.
    assert all(np.min(np.abs(found - time)) < 0.015 for time in expected)
    bar_starts = [found.seconds for found in analysis.beats if found.bar_start]
    expected_bars = FIRST_BEAT + (pickup + 4 * np.arange(5)) * beat
    assert all(np.min(np.abs(np.array(bar_starts) - time)) < 0.015 for time in expected_bars)
