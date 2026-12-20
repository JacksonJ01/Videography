# Vela YouTube transcript and clipping pipeline

This folder is the shared, portable version of Vela's local transcript-first YouTube workflow. It collects one source at a time, produces an English timecoded transcript, waits for a person or agent to select source ranges, and exports MP4 review clips with matching transcript slices. Audio, video, model files and exports stay on the operator's computer. The repository contains code and instructions only.

## Capabilities available now

1. **Single-video intake:** `yt-dlp` reads title, ID and duration from an allowed YouTube URL. The tool rejects other hosts and playlists. `source.json` records the supplied URL, source ID, title, duration and collection time.
2. **Audio-first collection:** `transcribe` downloads audio before any video. This makes a transcript available without fetching a long visual source. A nonempty existing audio file with the same ID is reused.
3. **English ASR:** Faster-Whisper writes segment and word timestamps to JSON and captions to SRT and VTT. The default model is `base.en`; the transcriber uses CPU `int8`, voice activity filtering and word timestamps.
4. **Long-form chunking:** the default 600-second FLAC chunks are transcribed separately and merged back onto the original source clock. `--chunk-seconds 0` uses one-pass transcription.
5. **Review-first selection:** transcription creates `clipRanges.template.json` with **no clips selected**. A reviewer must check the transcript against playback and enter the exact source in/out points.
6. **Clip manifests:** range times can be numeric seconds or `HH:MM:SS.mmm`. Default handles before and after each selection can be overridden per clip. Selected points and expanded cut points are both retained.
7. **Video on demand:** `clip` downloads the video only after ranges are entered. The default maximum height is 720, with MP4 preference. It can also use a local file through `--source-video` or the manifest's `sourceVideo` field.
8. **Encoded MP4 clips:** FFmpeg maps the first video stream and optional first audio stream, re-encodes video with the selected encoder, writes AAC audio and enables progressive MP4 playback. `auto` prefers `libx264` when available, then checks Windows H.264 encoders and MPEG-4.
9. **Matching clip transcripts:** with `sourceTranscript` present, each clip gets JSON, SRT and VTT. The JSON keeps original source times and clip-relative segment and word times.
10. **Basic QA and reporting:** each clip is decoded and checked against its expected duration. `clipRunReport.json` records source selection, expanded handles, encoder, paths, bytes, actual duration and decode result. The current duration tolerance is 0.75 seconds.
11. **Protective validation:** the tool rejects invalid ranges, wrong timebases, negative handles, ranges beyond source duration, mismatched YouTube IDs and accidental overwrite. Subprocess logs are saved with the job.

### Changes made for the shared repository

The four scripts came from the local `youtubeTranscriptClipPipeline.py`, `transcribe_chunked.py`, `transcribe_luke_direct.py` and `process_log.py`. **The workflow and clipping logic are the same; the files are not byte-for-byte identical.** This version removes hardcoded CapCut FFmpeg and local virtual-environment paths, runs with the active Python environment, searches `PATH` for FFmpeg, and accepts `VIDEOGRAPHY_FFMPEG` as an override. It places the scripts in one folder, defaults output to `outputs/`, adds `libx264` as the preferred automatic encoder, corrects VTT timestamps to `HH:MM:SS.mmm`, and includes requirements and ignore rules.

**Verification status:** three local runs passed. A synthetic local video produced the expected 2.50-second clip. A full YouTube run then exercised **audio download → chunked English ASR → manifest selection → video download → clip export → clip transcript → decode/duration report** on a 19-second YouTube source (`jNQXAC9IVRw`, used only for local verification). Finally, a new virtual environment on the same Windows computer installed only `requirements.txt` and ran that full workflow again with `tiny.en`. Its 1.00–10.00-second selection and 0.25-second handles produced a 9.47-second clip against 9.50 expected, with two transcript segments and `decodeStatus: passed`. No source media or test outputs were committed. This is a fresh-environment command-line check, **not** a test on a separate physical computer or in CI.

**Manual frame-level boundary check:** the source and export were both 15 fps. Comparing decoded images, the export's first frame matched source frame 12 at 0.80 seconds; its last frame matched source frame 153 at 10.20 seconds. The requested handle boundaries were 0.75 and 10.25 seconds. Each match is 0.05 seconds from the request, within one frame (about 0.067 seconds). Re-encoding changed pixels slightly, so the comparison used the closest visual match rather than identical hashes. Automating this check for every clip remains future work.

## Features planned, not implemented

1. A permitted, small automated fixture and CI that repeats download, ASR, manifest creation, clipping, transcript slicing and QA on another clean machine. The fresh virtual environment run above is not a cross-platform or repeatable CI gate.
2. A complete dependency lock and startup checks for Python, FFmpeg encoders, Node, `yt-dlp`, Faster-Whisper and model availability. PyAV is pinned to 18.1.1 now because the fresh environment's PyAV 19.1.0 failed with Faster-Whisper 1.2.1 at audio decode.
3. Checksums and media probes before reusing downloads; safe resume of incomplete jobs; source, license and credit evidence linked to each asset.
4. An edit decision list mapping `sourceVideoSeconds` to assembled `edit_seconds`, so music drops and visual events attach to the correct montage frames.
5. Contact sheets and boundary previews for approving exact source frames without uploading a full hearing to a chat.
6. Speaker diarization joined with visible-person tracking for optional crop suggestions. A visible face alone must not be treated as proof of who is speaking; a wide shot can keep the group.
7. Beat/action suggestions and optional time-remap or keyed-reveal passes. Speed ramps need source handles; green-screen cuts need a usable matte or supplied alpha asset and visual review.
8. Automated frame-level in/out verification for every clip, audio continuity/loudness checks, caption timing, vertical crop review and phone-size playback QA. The single manual frame check above does not replace a pipeline gate.

## How to use

### 1. Prepare an environment

From this folder, create and activate a Python virtual environment, then install:

```bash
python -m venv .venv
# Activate .venv with the command for your shell.
python -m pip install -r requirements.txt
ffmpeg -version
node --version
```

Use the **same Python environment** for `yt-dlp` and Faster-Whisper. The code finds `ffmpeg` on `PATH`; if needed, set `VIDEOGRAPHY_FFMPEG` to its full executable path. PowerShell example:

```powershell
$env:VIDEOGRAPHY_FFMPEG = 'D:\tools\ffmpeg\bin\ffmpeg.exe'
```

That path is illustrative. Node is used by the configured YouTube JavaScript runtime. No cookies, account credentials or model files are bundled. The first ASR run may need to obtain its model.

### 2. Make a source transcript

```bash
python youtube_transcript_clip_pipeline.py transcribe 'https://www.youtube.com/watch?v=VIDEO_ID' --out-root ./outputs
```

Optional: `--model base.en` chooses the model; `--chunk-seconds 600` changes chunk size; `--chunk-seconds 0` disables chunking. The command prints `pipelineReport.json` and creates a job folder like:

```text
outputs/TITLE-VIDEO_ID/
  source.json
  pipelineReport.json
  clipRanges.template.json
  audio/VIDEO_ID.<extension>
  transcript/transcript.json
  transcript/transcript.srt
  transcript/transcript.vtt
  pipelineLogs/
```

Chunked ASR also creates intermediate chunk audio, transcripts and logs under `transcript/`. Read the SRT or JSON to find candidates, then **play the source** to verify words, speaker, visible action and exact boundaries. ASR timestamps are review anchors, not final editorial proof.

### 3. Select ranges in the manifest

The generated template contains the source URL, ID, title, absolute `sourceTranscript` path, `timebase: "sourceVideoSeconds"`, default handles and an empty `clips` array. Keep its metadata and fill the array. Example:

```json
{
  "sourceTranscript": "/absolute/path/to/transcript/transcript.json",
  "sourceUrl": "https://www.youtube.com/watch?v=VIDEO_ID",
  "sourceVideoId": "VIDEO_ID",
  "sourceTitle": "Example source",
  "timebase": "sourceVideoSeconds",
  "defaultHandleBeforeSeconds": 0.5,
  "defaultHandleAfterSeconds": 0.5,
  "clips": [
    {"name": "opening-answer", "start": "00:01:12.400", "end": "00:01:35.800"},
    {"name": "later-reaction", "start": 183.2, "end": 201.0,
     "handleBeforeSeconds": 1.0, "handleAfterSeconds": 1.5}
  ]
}
```

`start` and `end` measure from the original video start. Handles expand the exported MP4 around those points and are clamped to source bounds. Use distinct names, since sanitized names become output filenames. If a job folder moves to another computer, update its absolute `sourceTranscript` path.

### 4. Cut and inspect the clips

```bash
python youtube_transcript_clip_pipeline.py clip ./outputs/TITLE-VIDEO_ID/clipRanges.template.json
```

The tool downloads video at this stage, exports MP4s to `clips/`, writes matching clip transcripts when available, and writes `clips/clipRunReport.json`. It refuses to replace clips unless you pass `--overwrite`. A custom output folder, height cap and encoder are available:

```bash
python youtube_transcript_clip_pipeline.py clip ./job/clipRanges.template.json \
  --out-dir ./job/review-clips --max-height 1080 --encoder libx264
```

To cut an already available local video, pass `--source-video ./source.mp4` or add `"sourceVideo": "/absolute/path/source.mp4"` to the manifest. You can omit `sourceUrl` and `sourceTranscript` for a local-only job; it will still produce clips and a QA report, but no clip transcript files.

Review `clipRunReport.json` with the MP4s. `sourceStartSeconds` and `sourceEndSeconds` are the selected material; `actualClipStartSeconds` and `actualClipEndSeconds` include handles. The separate `clipRelativeSeconds` transcript starts at the exported MP4's first frame. A multi-clip edit needs another clock, `edit_seconds`; this package does not yet create it. Never use clip-relative or music-bed timestamps as source cut points.

## Limits and troubleshooting

- A nonempty existing download is reused without a checksum or full decode check. Inspect unexpected media. YouTube requests can fail as site behavior changes; use `pipelineLogs/` to diagnose, and do not bypass access controls.
- `decodeStatus: passed` plus a duration within 0.75 seconds does not prove frame-perfect in/out points, usable cropping, clean audio, accurate captions or rights. Inspect each clip in a player.
- `transcribe` requires `yt-dlp` and Faster-Whisper in the active Python environment. `clip --source-video` works without ASR packages. `--max-height` affects the clip-stage video download, not audio-only transcription.
- The tool does not automatically pick quotes, identify speakers, translate, reframe, assemble a montage, sync music, grant media rights or publish. Those are separate workflow stages.
- Job reports can contain source URLs and local absolute paths. Do not commit `outputs/`, downloaded media, caches, cookies, credentials or personal logs. Source access and reuse rights require separate review before release.

For handoff, give Quill the original transcript and source ID; give Mosaic approved clips plus `clipRunReport.json`; give Vela the visual/source notes. Covenant reviews reuse rights, and Jared approves public posting. Map source time to edit time before applying Mosaic's sound cues or Vela's motion cue plan.
