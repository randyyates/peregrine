"""Speech recognition with faster-whisper, for the backends that use it. The recognition worker's Python has it."""


def load(name, device, kind):
    """See stt_load() in contract/audio.py."""
    from faster_whisper import WhisperModel
    model = WhisperModel(name, device=device, compute_type=kind)

    def transcribe(sound):
        segs, _ = model.transcribe(sound, language="en", beam_size=1, without_timestamps=True,
                                   condition_on_previous_text=False, temperature=0.0)     # guessing again makes words out of noise
        return [(s.text, s.no_speech_prob, s.avg_logprob) for s in segs]
    return transcribe
