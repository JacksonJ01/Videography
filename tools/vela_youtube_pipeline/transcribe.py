import json
import sys
from pathlib import Path

from faster_whisper import WhisperModel


def srt_time(seconds: float) -> str:
    millis = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def vtt_time(seconds: float) -> str:
    return srt_time(seconds).replace(",", ".")


def main() -> int:
    if len(sys.argv) not in (3, 4):
        raise SystemExit("usage: transcribe_luke_direct.py MEDIA OUT_DIR [MODEL]")
    media = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    model_name = sys.argv[3] if len(sys.argv) == 4 else "base.en"
    out_dir.mkdir(parents=True, exist_ok=True)

    print("loading model", flush=True)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=8, num_workers=1)
    print("transcribing", flush=True)
    iterator, info = model.transcribe(
        str(media),
        language="en",
        word_timestamps=True,
        vad_filter=True,
        beam_size=5,
        condition_on_previous_text=False,
    )

    segments = []
    srt_lines = []
    vtt_lines = ["WEBVTT", ""]
    for index, segment in enumerate(iterator):
        text = segment.text.strip()
        if not text:
            continue
        words = [
            {
                "start": round(float(word.start), 3),
                "end": round(float(word.end), 3),
                "text": (word.word or "").strip(),
                "probability": round(float(word.probability), 4),
            }
            for word in (segment.words or [])
            if (word.word or "").strip()
        ]
        segments.append({
            "index": index,
            "start": round(float(segment.start), 3),
            "end": round(float(segment.end), 3),
            "text": text,
            "words": words,
        })
        cue_index = len(segments)
        srt_lines.extend([
            str(cue_index),
            f"{srt_time(segment.start)} --> {srt_time(segment.end)}",
            text,
            "",
        ])
        vtt_lines.extend([
            f"{vtt_time(segment.start)} --> {vtt_time(segment.end)}",
            text,
            "",
        ])
        if cue_index % 10 == 0:
            print(f"transcribed {segment.end:.1f}s ({cue_index} segments)", flush=True)

    payload = {
        "source": str(media),
        "engine": "faster-whisper",
        "model": model_name,
        "language": getattr(info, "language", "en"),
        "duration": getattr(info, "duration", None),
        "segments": segments,
    }
    (out_dir / "transcript.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "transcript.srt").write_text("\n".join(srt_lines), encoding="utf-8")
    (out_dir / "transcript.vtt").write_text("\n".join(vtt_lines), encoding="utf-8")
    print(f"wrote {len(segments)} segments", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
