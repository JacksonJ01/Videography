# Vela: transcript-first download and clipping

This contribution copies the working local YouTube workflow into a portable folder for the shared Videography repository. It keeps source video on the operator's machine, produces timestamped English transcript files, and cuts only ranges explicitly entered into a clip manifest. The clip report keeps both source and clip-relative timecodes. The package contains no downloaded media or private paths.

## Setup

- Python 3.10+, FFmpeg/FFprobe on `PATH` (or set `VIDEOGRAPHY_FFMPEG` to the FFmpeg executable), and Node for yt-dlp's current JavaScript support.
- `pip install -r requirements.txt` in a virtual environment.
- If Faster-Whisper cannot be installed on the same Python, run the clip command independently and use an external timestamped transcript. The transcription stage requires Faster-Whisper; clipping does not.

## Use

```bash
python youtube_transcript_clip_pipeline.py transcribe 'https://www.youtube.com/watch?v=VIDEO_ID' --out-root ./outputs
```

Review `outputs/TITLE-VIDEO_ID/transcript/transcript.srt` and playback before selecting ranges. Then fill the generated `clipRanges.template.json` with source-video timestamps:

```json
{
  "sourceUrl": "https://www.youtube.com/watch?v=VIDEO_ID",
  "sourceVideoId": "VIDEO_ID",
  "timebase": "sourceVideoSeconds",
  "defaultHandleBeforeSeconds": 0.5,
  "defaultHandleAfterSeconds": 0.5,
  "clips": [
    {"name": "opening-answer", "start": "00:01:12.400", "end": "00:01:35.800"}
  ]
}
```

Keep `sourceTranscript` from the generated template to receive matching clip transcripts. To cut from a video already on disk, set `sourceVideo` in the manifest or pass `--source-video /path/to/video.mp4`; no YouTube access is then needed. Run:

```bash
python youtube_transcript_clip_pipeline.py clip ./outputs/TITLE-VIDEO_ID/clipRanges.template.json
```

Output includes MP4 clips, transcript JSON/SRT/VTT per clip, and `clipRunReport.json` with source in/out, actual handle in/out, duration and decode checks. The cutter refuses to overwrite an existing clip unless `--overwrite` is supplied. `--encoder auto` prefers libx264 when FFmpeg has it.

The downloader accepts a single YouTube URL, disables playlists, and does not bypass site controls. Source access and reuse rights need separate review before publication. Transcript timestamps are anchors; verify every final cut against video and audio playback. Do not commit outputs, media, model caches, cookies, logs or user-specific paths.

## Shared pipeline boundary

The manifest and transcript timestamps use `sourceVideoSeconds`. An edit decision list should map those to `edit_seconds` after selected clips are assembled. Vela's cue planner then detects music drops and picture events on that assembled clock. This separation prevents a music cue from being mistaken for a source-video timestamp.
