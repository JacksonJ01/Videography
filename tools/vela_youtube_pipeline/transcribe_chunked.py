"""Chunk a long audio file, transcribe each chunk, and merge timestamps.

This keeps the existing local faster-whisper English ASR workflow but avoids
loading multi-hour media into one NumPy spectrogram allocation.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from process_log import run_logged


ROOT = Path(__file__).resolve().parent
FFMPEG = Path(os.environ.get("VIDEOGRAPHY_FFMPEG") or shutil.which("ffmpeg") or "__missing_ffmpeg__")
ASR_PYTHON = Path(sys.executable)
TRANSCRIBER = ROOT / "transcribe.py"


def srt_time(seconds: float) -> str:
    millis = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def vtt_time(seconds: float) -> str:
    return srt_time(seconds).replace(",", ".")


def run(command: list[str], log_path: Path) -> None:
    completed = run_logged(command, log_path)
    if completed.returncode != 0:
        raise RuntimeError(f"Command failed ({completed.returncode}); see {log_path}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("media", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--model", default="base.en")
    parser.add_argument("--chunk-seconds", type=int, default=600)
    args = parser.parse_args()

    if not FFMPEG.exists():
        raise SystemExit(f"ffmpeg not found: {FFMPEG}")
    if not ASR_PYTHON.exists():
        raise SystemExit(f"ASR environment not found: {ASR_PYTHON}")
    if not TRANSCRIBER.exists():
        raise SystemExit(f"transcriber not found: {TRANSCRIBER}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    chunks_dir = args.out_dir / "audio_chunks"
    chunk_transcripts = args.out_dir / "chunk_transcripts"
    logs_dir = args.out_dir / "chunk_logs"
    chunks_dir.mkdir(exist_ok=True)
    chunk_transcripts.mkdir(exist_ok=True)
    logs_dir.mkdir(exist_ok=True)

    existing_chunks = sorted(chunks_dir.glob("chunk_*.flac"))
    if not existing_chunks:
        run([
            str(FFMPEG), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(args.media), "-map", "0:a:0", "-ac", "1", "-ar", "16000",
            "-c:a", "flac", "-f", "segment", "-segment_time", str(args.chunk_seconds),
            "-reset_timestamps", "1", str(chunks_dir / "chunk_%03d.flac"),
        ], logs_dir / "split.log")
    chunks = sorted(chunks_dir.glob("chunk_*.flac"))
    if not chunks:
        raise SystemExit("No audio chunks were created")

    for index, chunk in enumerate(chunks):
        chunk_out = chunk_transcripts / chunk.stem
        transcript = chunk_out / "transcript.json"
        if transcript.exists():
            print(f"reusing {chunk.name}", flush=True)
            continue
        print(f"transcribing {chunk.name} ({index + 1}/{len(chunks)})", flush=True)
        run([
            str(ASR_PYTHON), str(TRANSCRIBER), str(chunk), str(chunk_out), args.model,
        ], logs_dir / f"{chunk.stem}.log")

    merged_segments: list[dict] = []
    total_duration = 0.0
    for index, chunk in enumerate(chunks):
        payload = json.loads((chunk_transcripts / chunk.stem / "transcript.json").read_text(encoding="utf-8"))
        offset = index * args.chunk_seconds
        total_duration = max(total_duration, offset + float(payload.get("duration") or 0.0))
        for segment in payload.get("segments", []):
            merged = dict(segment)
            merged["index"] = len(merged_segments)
            merged["start"] = round(float(segment["start"]) + offset, 3)
            merged["end"] = round(float(segment["end"]) + offset, 3)
            merged["words"] = [
                dict(word, start=round(float(word["start"]) + offset, 3), end=round(float(word["end"]) + offset, 3))
                for word in segment.get("words", [])
            ]
            merged_segments.append(merged)

    merged_payload = {
        "source": str(args.media),
        "engine": "faster-whisper-chunked",
        "model": args.model,
        "language": "en",
        "duration": round(total_duration, 3),
        "chunk_seconds": args.chunk_seconds,
        "chunks": len(chunks),
        "segments": merged_segments,
    }
    (args.out_dir / "transcript.json").write_text(json.dumps(merged_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    srt_lines: list[str] = []
    vtt_lines = ["WEBVTT", ""]
    for index, segment in enumerate(merged_segments, 1):
        srt_lines.extend([str(index), f"{srt_time(segment['start'])} --> {srt_time(segment['end'])}", segment["text"], ""])
        vtt_lines.extend([f"{vtt_time(segment['start'])} --> {vtt_time(segment['end'])}", segment["text"], ""])
    (args.out_dir / "transcript.srt").write_text("\n".join(srt_lines), encoding="utf-8")
    (args.out_dir / "transcript.vtt").write_text("\n".join(vtt_lines), encoding="utf-8")
    print(f"wrote {len(merged_segments)} segments to {args.out_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
