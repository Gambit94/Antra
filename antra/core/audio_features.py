"""Local estimates for lossless files. Do not invent values for silence."""
import logging
import threading

log = logging.getLogger(__name__)
_slots = threading.BoundedSemaphore(2)


def estimate(samples, rate=11025):
    import numpy as np
    if len(samples) < 8 * rate or np.max(np.abs(samples)) < 1e-4:
        return None, None
    hop, width = 110, 4096
    frames = np.lib.stride_tricks.sliding_window_view(samples, width)[::hop]
    window = np.hanning(width).astype("f")
    freqs = np.fft.rfftfreq(width, 1 / rate)
    use = (freqs > 55) & (freqs < 2200)
    notes = np.rint(69 + 12 * np.log2(freqs[use] / 440)).astype(int) % 12
    chroma = np.zeros(12)
    flux = []
    prev = np.zeros(width // 2 + 1)
    for start in range(0, len(frames), 128):
        spec = np.abs(np.fft.rfft(frames[start:start+128] * window))
        chroma += np.bincount(notes, weights=spec[:, use].sum(axis=0), minlength=12)
        spectrum = np.log1p(spec)
        flux.extend(np.maximum(0, np.diff(spectrum, axis=0, prepend=prev[None, :])).sum(axis=1))
        prev = spectrum[-1]
    onset = np.asarray(flux)
    onset -= onset.mean()
    size = 1 << (2 * len(onset)).bit_length()
    corr = np.fft.irfft(np.abs(np.fft.rfft(onset, size)) ** 2, size)
    lags = np.arange(round(60*rate/hop/200), round(60*rate/hop/65)+1)
    tempos = 60 * rate / hop / lags
    best = np.argmax(corr[lags] * np.exp(-.5 * (np.log2(tempos / 118) / 1.25)**2))
    lag = int(lags[best])
    # Prefer the faster pulse only when the intervening beats are as strong.
    if lag >= 2 * lags[0]:
        half = lag // 2
        strongest = half - 1 + int(np.argmax(corr[half-1:half+2]))
        if corr[strongest] >= .98 * corr[lag]:
            lag = strongest
    bpm = None
    if corr[lag] > .12 * corr[0]:
        # Refine over several beats. A one-frame error at 155 BPM otherwise
        # shifts the estimate by four BPM.
        peaks = []
        for multiple in range(1, 7):
            around = multiple * lag
            radius = multiple + 1
            k = around - radius + int(np.argmax(corr[around-radius:around+radius+1]))
            if corr[k] > .5 * corr[lag]:
                peaks.append(k / multiple)
        if peaks:
            bpm = int(round(60 * rate / hop / np.median(peaks)))
    profiles = {
        "": [6.35,2.23,3.48,2.33,4.38,4.09,2.52,5.19,2.39,3.66,2.29,2.88],
        "m": [6.33,2.68,3.52,5.38,2.60,3.53,2.54,4.75,3.98,2.69,3.34,3.17],
    }
    if not chroma.std():
        return bpm, None
    names = "C C# D Eb E F F# G Ab A Bb B".split()
    score, key = max((np.corrcoef(chroma, np.roll(p, i))[0, 1], names[i] + suffix)
                     for i in range(12) for suffix, p in profiles.items())
    return bpm, key if score >= .55 else None


def analyze(samples, track):
    try:
        import numpy as np
        with _slots:
            track.bpm, track.initial_key = estimate(np.frombuffer(samples, dtype="<f4"))
    except Exception as exc:
        log.warning("Audio analysis unavailable for %s (%s)", track.title, type(exc).__name__)
