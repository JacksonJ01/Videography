"""Download one authorized YouTube video, create timestamped ASR, and cut approved ranges.

Workflow:
  1. transcribe URL --out-root OUTPUT
  2. Review transcript/transcript.srt or transcript/transcript.json and edit clipRanges.template.json
  3. clip clipRanges.template.json

All transcript and clip times use seconds on the original downloaded video's timeline.
The video stays local; transcript text is the compact review artifact.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from process_log import run_logged
from urllib.parse import urlparse


Root = Path(__file__).resolve().parent
Ffmpeg = Path(os.environ.get("VIDEOGRAPHY_FFMPEG") or shutil.which("ffmpeg") or "__missing_ffmpeg__")
AsrPython = Path(sys.executable)
Transcriber = Root / "transcribe.py"
AllowedHosts = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}
VideoExtensions = {".mp4", ".mkv", ".webm", ".mov", ".avi"}
AudioExtensions = {".m4a", ".webm", ".opus", ".mp3", ".aac", ".wav", ".flac"}


def checkUrl(value: str) -> str:
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in AllowedHosts:
        raise argparse.ArgumentTypeError("Enter a YouTube video URL")
    return value.strip()


def safeName(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9.-]+", "-", value).strip("-.")
    return cleaned[:100] or "youtube-video"


def runLogged(command: list[str], logPath: Path) -> subprocess.CompletedProcess[str]:
    return run_logged(command, logPath)


def probeYouTube(url: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--skip-download",
         "--dump-single-json", url],
        text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"YouTube metadata lookup failed: {(result.stderr or result.stdout)[-1200:]}")
    payload = json.loads(result.stdout)
    if payload.get("_type") == "playlist" or payload.get("entries"):
        raise ValueError("Playlist URLs are not accepted; provide one video's URL")
    if not payload.get("id") or not payload.get("title"):
        raise ValueError("The YouTube response did not include a video ID and title")
    return payload


def findDownloadedVideo(videoDir: Path, videoId: str) -> Path | None:
    matches = [path for path in videoDir.glob(f"{videoId}.*")
               if path.is_file() and path.suffix.lower() in VideoExtensions]
    return next((path for path in matches if path.suffix.lower() == ".mp4"), matches[0] if matches else None)


def downloadVideo(url: str, videoId: str, videoDir: Path, logDir: Path, maxHeight: int) -> Path:
    videoDir.mkdir(parents=True, exist_ok=True)
    existing = findDownloadedVideo(videoDir, videoId)
    if existing and existing.stat().st_size:
        return existing
    formatSpec = f"bestvideo[height<={maxHeight}][ext=mp4]+bestaudio[ext=m4a]/best[height<={maxHeight}][ext=mp4]/best"
    command = [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-part",
        "--restrict-filenames", "--js-runtimes", "node", "--remote-components", "ejs:github",
        "-f", formatSpec, "--merge-output-format", "mp4", "--ffmpeg-location", str(Ffmpeg.parent),
        "-o", str(videoDir / f"{videoId}.%(ext)s"), url,
    ]
    result = runLogged(command, logDir / f"{videoId}-download.log")
    videoPath = findDownloadedVideo(videoDir, videoId)
    if result.returncode != 0 or not videoPath or not videoPath.stat().st_size:
        raise RuntimeError(f"Video download failed; see {logDir / f'{videoId}-download.log'}")
    return videoPath


def downloadAudio(url: str, videoId: str, audioDir: Path, logDir: Path) -> Path:
    audioDir.mkdir(parents=True, exist_ok=True)
    existing = [path for path in audioDir.glob(f"{videoId}.*")
                if path.is_file() and path.suffix.lower() in AudioExtensions and path.stat().st_size]
    if existing:
        return existing[0]
    result = runLogged([
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-part",
        "--restrict-filenames", "--js-runtimes", "node", "--remote-components", "ejs:github",
        "-f", "bestaudio/best", "-o", str(audioDir / f"{videoId}.%(ext)s"), url,
    ], logDir / f"{videoId}-audio-download.log")
    downloaded = [path for path in audioDir.glob(f"{videoId}.*")
                  if path.is_file() and path.suffix.lower() in AudioExtensions and path.stat().st_size]
    if result.returncode != 0 or not downloaded:
        raise RuntimeError(f"Audio download failed; see {logDir / f'{videoId}-audio-download.log'}")
    return downloaded[0]


def runTranscription(audioPath: Path, videoId: str, transcriptDir: Path,
                     logDir: Path, model: str, chunkSeconds: int) -> Path:
    transcriptJson = transcriptDir / "transcript.json"
    if transcriptJson.exists():
        try:
            existing = json.loads(transcriptJson.read_text(encoding="utf-8"))
            if (existing.get("sourceVideoId") == videoId and existing.get("segments") is not None
                    and (transcriptDir / "transcript.srt").is_file()
                    and (transcriptDir / "transcript.vtt").is_file()):
                return transcriptJson
        except (json.JSONDecodeError, OSError):
            pass

    transcriptDir.mkdir(parents=True, exist_ok=True)
    if chunkSeconds > 0:
        # Chunked ASR avoids loading long recordings into one large spectrogram.
        result = runLogged([
            str(AsrPython), str(Root / "transcribe_chunked.py"), str(audioPath),
            str(transcriptDir), "--model", model, "--chunk-seconds", str(chunkSeconds),
        ], logDir / "transcription.log")
    else:
        result = runLogged([str(AsrPython), str(Transcriber), str(audioPath), str(transcriptDir), model],
                           logDir / "transcription.log")
    if result.returncode != 0 or not transcriptJson.exists():
        raise RuntimeError(f"Transcription failed; see {logDir / 'transcription.log'}")

    payload = json.loads(transcriptJson.read_text(encoding="utf-8"))
    payload["sourceAudio"] = str(audioPath.resolve())
    payload["sourceVideoId"] = videoId
    payload["sourceTimebase"] = "sourceVideoSeconds"
    payload["audioOffsetSeconds"] = 0
    transcriptJson.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return transcriptJson


def writeClipTemplate(jobDir: Path, transcriptJson: Path, sourceUrl: str, videoId: str, title: str) -> Path:
    manifestPath = jobDir / "clipRanges.template.json"
    if not manifestPath.exists():
        manifest = {
            "sourceTranscript": str(transcriptJson.resolve()),
            "sourceUrl": sourceUrl,
            "sourceVideoId": videoId,
            "sourceTitle": title,
            "timebase": "sourceVideoSeconds",
            "defaultHandleBeforeSeconds": 0.0,
            "defaultHandleAfterSeconds": 0.0,
            "clips": [],
        }
        manifestPath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifestPath


def transcribeCommand(args: argparse.Namespace) -> int:
    if args.maxHeight < 1 or args.chunkSeconds < 0:
        raise ValueError("Maximum video height must be positive; chunk size must be zero or greater")
    if not Ffmpeg.is_file():
        raise FileNotFoundError(f"FFmpeg not found: {Ffmpeg}")
    if not AsrPython.is_file() or not Transcriber.is_file():
        raise FileNotFoundError("Local Faster-Whisper environment or transcriber is missing")
    if args.chunkSeconds > 0 and not (Root / "tools" / "transcribe_chunked.py").is_file():
        raise FileNotFoundError("Chunked transcriber is missing")

    metadata = probeYouTube(args.url)
    videoId = str(metadata["id"])
    jobDir = args.outRoot / f"{safeName(str(metadata['title']))}-{videoId}"
    logDir = jobDir / "pipelineLogs"
    jobDir.mkdir(parents=True, exist_ok=True)
    (jobDir / "source.json").write_text(json.dumps({
        "sourceUrl": args.url,
        "sourceVideoId": videoId,
        "title": metadata["title"],
        "durationSeconds": metadata.get("duration"),
        "webpageUrl": metadata.get("webpage_url", args.url),
        "downloadedAtLocal": datetime.now().astimezone().isoformat(timespec="seconds"),
        "rightsNote": "Local reference workflow; confirm access and reuse permissions separately.",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    audioPath = downloadAudio(args.url, videoId, jobDir / "audio", logDir)
    transcriptJson = runTranscription(audioPath, videoId, jobDir / "transcript", logDir,
                                      args.model, args.chunkSeconds)
    manifestPath = writeClipTemplate(jobDir, transcriptJson, args.url, videoId, str(metadata["title"]))
    report = {
        "status": "transcript_ready",
        "sourceAudio": str(audioPath.resolve()),
        "sourceVideoId": videoId,
        "durationSeconds": metadata.get("duration"),
        "transcriptJson": str(transcriptJson.resolve()),
        "transcriptSrt": str((transcriptJson.parent / "transcript.srt").resolve()),
        "transcriptVtt": str((transcriptJson.parent / "transcript.vtt").resolve()),
        "clipManifestTemplate": str(manifestPath.resolve()),
        "nextStep": "Review the timestamped transcript, fill the clips array in clipRanges.template.json, then run the clip command.",
    }
    (jobDir / "pipelineReport.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def parseTime(value: int | float | str, fieldName: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{fieldName} must be seconds or HH:MM:SS[.mmm]")
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        textValue = value.strip()
        if ":" not in textValue:
            seconds = float(textValue)
        else:
            parts = textValue.split(":")
            if len(parts) != 3:
                raise ValueError(f"{fieldName} timestamp must use HH:MM:SS[.mmm]")
            hours = int(parts[0])
            minutes = int(parts[1])
            secondPart = float(parts[2])
            if minutes >= 60 or secondPart >= 60:
                raise ValueError(f"{fieldName} timestamp minutes and seconds must be below 60")
            seconds = hours * 3600 + minutes * 60 + secondPart
    else:
        raise ValueError(f"{fieldName} must be seconds or HH:MM:SS[.mmm]")
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"{fieldName} must be a finite, non-negative time")
    return seconds


def mediaDuration(videoPath: Path) -> float:
    result = subprocess.run([str(Ffmpeg), "-hide_banner", "-i", str(videoPath)],
                            text=True, capture_output=True, check=False)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
    if not match:
        raise RuntimeError(f"Could not read source duration for {videoPath}")
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def availableVideoEncoders() -> set[str]:
    result = subprocess.run([str(Ffmpeg), "-hide_banner", "-encoders"],
                            text=True, capture_output=True, check=False)
    return set(re.findall(r"\b(?:libx264|h264_mf|h264_amf|h264_nvenc|mpeg4)\b", result.stdout))


def encoderArguments(requested: str) -> tuple[str, list[str]]:
    encoders = availableVideoEncoders()
    if requested != "auto":
        if requested not in encoders:
            raise RuntimeError(f"Requested video encoder is unavailable: {requested}")
        selected = requested
    else:
        selected = next((name for name in ("libx264", "h264_mf", "h264_amf", "h264_nvenc", "mpeg4") if name in encoders), None)
        if not selected:
            raise RuntimeError("No compatible H.264/MPEG-4 video encoder is available")
    if selected == "libx264":
        return selected, ["-c:v", selected, "-preset", "medium", "-crf", "20"]
    if selected == "h264_mf":
        return selected, ["-c:v", selected, "-rate_control", "quality", "-quality", "80", "-scenario", "archive"]
    if selected == "h264_amf":
        return selected, ["-c:v", selected, "-usage", "high_quality", "-quality", "quality", "-rc", "qvbr", "-qvbr_quality_level", "22"]
    if selected == "h264_nvenc":
        return selected, ["-c:v", selected, "-preset", "p5", "-rc", "vbr", "-cq", "22"]
    return selected, ["-c:v", selected, "-q:v", "3"]


def verifyClip(videoPath: Path, expectedDuration: float) -> dict:
    decoded = subprocess.run(
        [str(Ffmpeg), "-hide_banner", "-v", "error", "-i", str(videoPath), "-f", "null", "-"],
        text=True, capture_output=True, check=False,
    )
    if decoded.returncode != 0:
        raise RuntimeError(f"Clip decode check failed for {videoPath}: {decoded.stderr[-1000:]}")
    actualDuration = mediaDuration(videoPath)
    delta = abs(actualDuration - expectedDuration)
    if delta > 0.75:
        raise RuntimeError(f"Clip duration check failed for {videoPath}: expected {expectedDuration:.3f}s, got {actualDuration:.3f}s")
    return {"decodeStatus": "passed", "actualDurationSeconds": round(actualDuration, 3),
            "durationDeltaSeconds": round(delta, 3)}


def formatSrtTime(seconds: float) -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    wholeSeconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{wholeSeconds:02d},{milliseconds:03d}"


def formatVttTime(seconds: float) -> str:
    return formatSrtTime(seconds).replace(",", ".")


def writeSectionTranscript(sourceTranscript: dict, clipName: str, cutStart: float,
                           cutEnd: float, outDir: Path) -> dict:
    sectionSegments = []
    srtLines = []
    vttLines = ["WEBVTT", ""]
    for segment in sourceTranscript.get("segments", []):
        segmentStart = float(segment.get("start", 0))
        segmentEnd = float(segment.get("end", segmentStart))
        if segmentEnd <= cutStart or segmentStart >= cutEnd:
            continue
        clippedStart = max(segmentStart, cutStart)
        clippedEnd = min(segmentEnd, cutEnd)
        item = dict(segment)
        item["sourceStartSeconds"] = round(clippedStart, 3)
        item["sourceEndSeconds"] = round(clippedEnd, 3)
        item["start"] = round(clippedStart - cutStart, 3)
        item["end"] = round(clippedEnd - cutStart, 3)
        if isinstance(item.get("words"), list):
            keptWords = []
            for word in item["words"]:
                wordStart = float(word.get("start", 0))
                wordEnd = float(word.get("end", wordStart))
                if wordEnd <= cutStart or wordStart >= cutEnd:
                    continue
                clippedWord = dict(word)
                clippedWord["sourceStartSeconds"] = round(max(wordStart, cutStart), 3)
                clippedWord["sourceEndSeconds"] = round(min(wordEnd, cutEnd), 3)
                clippedWord["start"] = round(max(wordStart, cutStart) - cutStart, 3)
                clippedWord["end"] = round(min(wordEnd, cutEnd) - cutStart, 3)
                keptWords.append(clippedWord)
            item["words"] = keptWords
        sectionSegments.append(item)
        textValue = str(segment.get("text", "")).strip()
        if textValue:
            srtLines.extend([str(len(sectionSegments)),
                             f"{formatSrtTime(item['start'])} --> {formatSrtTime(item['end'])}",
                             textValue, ""])
            vttLines.extend([f"{formatVttTime(item['start'])} --> {formatVttTime(item['end'])}", textValue, ""])

    payload = {
        "sourceVideo": sourceTranscript.get("sourceVideo"),
        "sourceVideoId": sourceTranscript.get("sourceVideoId"),
        "clipName": clipName,
        "sourceTimeRangeSeconds": [round(cutStart, 3), round(cutEnd, 3)],
        "timebase": "clipRelativeSeconds",
        "engine": sourceTranscript.get("engine"),
        "model": sourceTranscript.get("model"),
        "segments": sectionSegments,
    }
    jsonPath = outDir / f"{clipName}.transcript.json"
    srtPath = outDir / f"{clipName}.transcript.srt"
    vttPath = outDir / f"{clipName}.transcript.vtt"
    jsonPath.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    srtPath.write_text("\n".join(srtLines), encoding="utf-8")
    vttPath.write_text("\n".join(vttLines), encoding="utf-8")
    return {"transcriptJson": str(jsonPath), "transcriptSrt": str(srtPath),
            "transcriptVtt": str(vttPath), "transcriptSegments": len(sectionSegments)}


def clipCommand(args: argparse.Namespace) -> int:
    manifestPath = args.manifest.resolve()
    manifest = json.loads(manifestPath.read_text(encoding="utf-8"))
    if not Ffmpeg.is_file():
        raise FileNotFoundError(f"FFmpeg not found: {Ffmpeg}")
    sourceValue = args.sourceVideo or manifest.get("sourceVideo")
    sourceUrl = manifest.get("sourceUrl")
    if sourceValue:
        sourcePath = Path(sourceValue).resolve()
        if not sourcePath.is_file():
            raise FileNotFoundError(f"Source video not found: {sourcePath}")
    elif sourceUrl:
        sourceUrl = checkUrl(str(sourceUrl))
        metadata = probeYouTube(sourceUrl)
        videoId = str(metadata["id"])
        expectedId = manifest.get("sourceVideoId")
        if expectedId and str(expectedId) != videoId:
            raise ValueError("Manifest sourceVideoId does not match the supplied sourceUrl")
        videoDir = manifestPath.parent / "video"
        logDir = manifestPath.parent / "pipelineLogs"
        sourcePath = downloadVideo(sourceUrl, videoId, videoDir, logDir, args.maxHeight).resolve()
    else:
        raise ValueError("Add sourceUrl to the manifest or pass --source-video")
    if manifest.get("timebase") not in {None, "sourceVideoSeconds"}:
        raise ValueError("Manifest timebase must be sourceVideoSeconds")
    clips = manifest.get("clips")
    if not isinstance(clips, list) or not clips:
        raise ValueError("Manifest clips must contain at least one approved range")

    duration = mediaDuration(sourcePath)
    transcriptPath = manifest.get("sourceTranscript")
    sourceTranscript = None
    if transcriptPath:
        transcriptFile = Path(transcriptPath).resolve()
        if not transcriptFile.is_file():
            raise FileNotFoundError(f"Source transcript not found: {transcriptFile}")
        sourceTranscript = json.loads(transcriptFile.read_text(encoding="utf-8"))
    outDir = (args.outDir or manifestPath.parent / "clips").resolve()
    outDir.mkdir(parents=True, exist_ok=True)
    defaultBefore = float(manifest.get("defaultHandleBeforeSeconds", 0))
    defaultAfter = float(manifest.get("defaultHandleAfterSeconds", 0))
    if not math.isfinite(defaultBefore) or not math.isfinite(defaultAfter) or min(defaultBefore, defaultAfter) < 0:
        raise ValueError("Default handles cannot be negative")

    selectedEncoder, videoEncoderArgs = encoderArguments(args.encoder)
    outputs = []
    for index, clip in enumerate(clips, 1):
        if not isinstance(clip, dict):
            raise ValueError(f"Clip entry {index} must be an object")
        clipName = safeName(str(clip.get("name", f"clip-{index:02d}")))
        start = parseTime(clip.get("start"), f"{clipName}.start")
        end = parseTime(clip.get("end"), f"{clipName}.end")
        if start >= end:
            raise ValueError(f"{clipName}: start must be earlier than end")
        if end > duration + 0.05:
            raise ValueError(f"{clipName}: end {end:.3f}s exceeds source duration {duration:.3f}s")
        before = float(clip.get("handleBeforeSeconds", defaultBefore))
        after = float(clip.get("handleAfterSeconds", defaultAfter))
        if not math.isfinite(before) or not math.isfinite(after) or min(before, after) < 0:
            raise ValueError(f"{clipName}: handles cannot be negative")
        cutStart = max(0.0, start - before)
        cutEnd = min(duration, end + after)
        outputPath = outDir / f"{clipName}.mp4"
        if outputPath.exists() and not args.overwrite:
            raise FileExistsError(f"Refusing to replace existing clip: {outputPath}; use --overwrite")

        command = [
            str(Ffmpeg), "-hide_banner", "-loglevel", "error", "-y" if args.overwrite else "-n",
            "-ss", f"{cutStart:.3f}", "-i", str(sourcePath), "-t", f"{cutEnd - cutStart:.3f}",
            "-map", "0:v:0", "-map", "0:a:0?",
            *videoEncoderArgs,
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(outputPath),
        ]
        result = subprocess.run(command, check=False)
        if result.returncode != 0 or not outputPath.is_file() or not outputPath.stat().st_size:
            raise RuntimeError(f"FFmpeg failed to create {outputPath}")
        quality = verifyClip(outputPath, cutEnd - cutStart)
        sectionOutput = writeSectionTranscript(sourceTranscript, clipName, cutStart, cutEnd, outDir) if sourceTranscript else {}
        outputs.append({
            "name": clipName,
            "sourceStartSeconds": start,
            "sourceEndSeconds": end,
            "actualClipStartSeconds": round(cutStart, 3),
            "actualClipEndSeconds": round(cutEnd, 3),
            "expectedDurationSeconds": round(cutEnd - cutStart, 3),
            **quality,
            **sectionOutput,
            "file": str(outputPath),
            "bytes": outputPath.stat().st_size,
        })

    resultManifest = {
        "status": "clips_created",
        "sourceVideo": str(sourcePath),
        "sourceVideoId": manifest.get("sourceVideoId"),
        "timebase": "sourceVideoSeconds",
        "encoder": selectedEncoder,
        "clips": outputs,
    }
    reportPath = outDir / "clipRunReport.json"
    reportPath.write_text(json.dumps(resultManifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(resultManifest, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Local YouTube download, timestamped transcription, and approved-range clipping")
    commands = parser.add_subparsers(dest="command", required=True)

    transcribeParser = commands.add_parser("transcribe", help="download one video and create timestamped transcript files")
    transcribeParser.add_argument("url", type=checkUrl)
    transcribeParser.add_argument("--out-root", dest="outRoot", type=Path, default=Root / "outputs")
    transcribeParser.add_argument("--model", default="base.en")
    transcribeParser.add_argument("--max-height", dest="maxHeight", type=int, default=720)
    transcribeParser.add_argument("--chunk-seconds", dest="chunkSeconds", type=int, default=600,
                                  help="ASR chunk size; set 0 to transcribe the extracted WAV in one pass")
    transcribeParser.set_defaults(handler=transcribeCommand)

    clipParser = commands.add_parser("clip", help="cut approved source timestamps from a JSON clip manifest")
    clipParser.add_argument("manifest", type=Path)
    clipParser.add_argument("--source-video", dest="sourceVideo", type=Path, default=None)
    clipParser.add_argument("--max-height", dest="maxHeight", type=int, default=720)
    clipParser.add_argument("--out-dir", dest="outDir", type=Path, default=None)
    clipParser.add_argument("--encoder", choices=("auto", "libx264", "h264_mf", "h264_amf", "h264_nvenc", "mpeg4"), default="auto",
                            help="video encoder; auto prefers libx264")
    clipParser.add_argument("--overwrite", action="store_true")
    clipParser.set_defaults(handler=clipCommand)

    args = parser.parse_args()
    try:
        return args.handler(args)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
