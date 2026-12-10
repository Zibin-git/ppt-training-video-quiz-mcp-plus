# -*- coding: utf-8 -*-
"""Per-sentence scene engine for one story of the PPT presentation app.

A story's narration, narration audio, subtitle timeline and AI images all use
one sentence timeline: sentence[i] -> its own TTS audio -> its own CogView
image -> a clip whose duration equals that audio -> one SRT entry.

Invoked as a subprocess by server.py, one story at a time. Reads the API key
from the environment/.env (or Windows registry) and never prints it.
"""
import argparse
import asyncio
import re
import subprocess
import time
from pathlib import Path

try:
    from . import config, llm
except ImportError:  # executed as a standalone script
    import config
    import llm

BASE = config.ROOT
DATA = config.STORAGE
FFMPEG = config.ffmpeg_path()
VOICE = config.VOICE
SENT_SPLIT = re.compile(r"(?<=[。！？!?；;])")
EN_SENT_SPLIT = re.compile(r"(?<=[.!?;])")


def sentence_splitter(language="zh"):
    return EN_SENT_SPLIT if str(language or "").lower().startswith("en") else SENT_SPLIT


def log(msg):
    print("[story-scene] " + str(msg), flush=True)


def get_key():
    return config.get_key()


def split_sentences(script, terms_text="", language="zh"):
    parts = [s.strip() for s in sentence_splitter(language).split(script) if s.strip()]
    # Edge TTS returns NoAudioReceived for punctuation-only fragments.
    parts = [p for p in parts if re.search(r"[\w\u4e00-\u9fff]", p)]
    if not parts:
        parts = [script.strip()]
    terms = []
    if terms_text:
        terms = [t.strip() for t in re.split(r"[,，\n]", terms_text) if t.strip()]
    out = []
    for i, s in enumerate(parts):
        term = terms[i] if i < len(terms) else ""
        if not term:
            term = re.sub(r"[，。！？；、,.!?;:：\s]", " ", s)[:24].strip()
        out.append({"text": s, "term": term})
    return out


def gen_image(term, dest, size):
    """Generate one image through the configured (pluggable) image provider."""
    prompt = "cinematic photo of " + term + ", photorealistic, high detail"
    for attempt in range(4):
        try:
            raw = llm.generate_image_bytes(prompt, size)
            if raw:
                dest.write_bytes(raw)
                return True
            log("  image response had no url/b64_json")
            return False
        except llm.LLMHTTPError as e:
            log("  image HTTP %d: %s" % (e.code, e.body))
            if e.code == 429:
                time.sleep(3 + attempt * 4)
                continue
            return False
        except llm.LLMError as e:
            log("  image provider error: %s" % str(e)[:200])
            return False
        except Exception as e:
            log("  image error: %s %s" % (type(e).__name__, str(e)[:160]))
            time.sleep(2)
    return False


async def tts_sentence(text, mp3_path, rate="+0%", voice=None):
    import edge_tts
    last = ""
    chosen = voice or VOICE
    for attempt in range(4):
        try:
            comm = edge_tts.Communicate(text, chosen, rate=rate)
            await comm.save(str(mp3_path))
            d = probe_duration(mp3_path)
            if d > 0:
                return d
            last = "empty audio"
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, str(e)[:120])
        log("  tts retry %d: %s" % (attempt + 1, last))
        await asyncio.sleep(2 + attempt * 3)
    raise RuntimeError("tts failed after retries: " + last)


def probe_duration(mp3_path):
    p = subprocess.run(
        [str(FFMPEG), "-i", str(mp3_path)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace"
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", p.stdout)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return 0.0


def video_sentence_indices(count, ratio):
    """Pick which sentence indices get a generated video clip.

    ratio=0 -> none. Otherwise at least one (the opening sentence), then
    spread evenly across the story so the visual upgrade is visible.
    """
    n = max(0, int(count or 0))
    if n == 0 or ratio <= 0:
        return set()
    want = max(1, min(n, int(round(n * ratio))))
    if want == 1:
        return {0}
    return {int(round(i * (n - 1) / float(want - 1))) for i in range(want)}


def motion_prompt(term, language="zh", aspect="16:9"):
    """Turn an image phrase into an animation prompt for CogVideoX."""
    clean = (term or "").strip().rstrip(",.")[:160]
    if str(language or "").lower().startswith("en"):
        return ("A short cinematic shot of %s. Slow, natural motion, "
                "subtle camera movement, consistent lighting, no text, "
                "no captions, no watermark." % clean)
    return ("一段电影感短视频：%s。镜头缓慢自然运动，光线稳定，"
            "画面连贯，不出现文字、字幕或水印。" % clean)


def gen_video_clip(term, png, raw_dest, clip_dest, duration, W, H, FFMPEG,
                   language="zh", aspect="16:9", on_status=None):
    """Generate one CogVideoX clip from the sentence's still image (i2v),
    then fit it to the exact sentence duration. Returns True on success.
    Raises on failure so the caller can fall back to zoompan.
    """
    size = {
        "16:9": "1920x1080", "9:16": "1080x1920", "1:1": "1024x1024",
    }.get(aspect, "1920x1080")
    payload = llm.generate_video(
        motion_prompt(term, language, aspect),
        image_path=png, size=size, duration=5,
        on_status=on_status,
    )
    raw_dest.write_bytes(payload)
    # Fit to exact sentence duration: pad by freezing last frame when short,
    # trim when long. Keep 24fps/yuv420p to match zoompan clips for concat.
    frames = max(24, int(round(duration * 24)))
    vf = ("scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
          "tpad=stop_mode=clone:stop_duration=10,"
          "trim=duration=%.3f,fps=24,setsar=1"
          % (W, H, W, H, duration))
    run([str(FFMPEG), "-y", "-i", str(raw_dest), "-vf", vf,
         "-frames:v", str(frames), "-an", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-r", "24", str(clip_dest)])
    return True


def srt_time(sec):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + p.stdout[-900:])
    return p.stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--story-index", required=True)
    ap.add_argument("--script", required=True)
    ap.add_argument("--terms", default="")
    ap.add_argument("--aspect", default="16:9")
    ap.add_argument("--out", required=True, help="story mp4 path")
    ap.add_argument("--size", default="1440x720")
    ap.add_argument("--ffmpeg", default="", help="path to ffmpeg executable")
    ap.add_argument("--language", default="zh", help="narration language: zh or en")
    ap.add_argument("--voice", default="", help="edge-tts voice name override")
    ap.add_argument("--video-ratio", default="0.0",
                    help="fraction of sentences upgraded to CogVideoX clips (0-1)")
    args = ap.parse_args()

    global FFMPEG
    if args.ffmpeg:
        FFMPEG = Path(args.ffmpeg).expanduser().resolve()
    voice = args.voice or config.voice_for(args.language)
    if not FFMPEG.exists():
        raise RuntimeError("FFmpeg not found: " + str(FFMPEG))
    # Each story gets its own work directory. Without this, story N would
    # reuse story N-1's index-named audio/image cache and silently narrate the
    # wrong sentences.
    out_path = Path(args.out)
    story_dir = out_path.parent / out_path.stem
    story_dir.mkdir(parents=True, exist_ok=True)
    work = story_dir / "scenes"
    work.mkdir(parents=True, exist_ok=True)

    aspect_map = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (960, 960)}
    W, H = aspect_map.get(args.aspect, (1280, 720))

    if not llm.credentials_ready():
        raise RuntimeError(
            "LLM/image provider not configured. Check .env (ZHIPU_API_KEY "
            "or PPTVS_LLM_API_KEY / PPTVS_IMAGE_API_KEY and provider URLs)."
        )

    sents = split_sentences(args.script, args.terms, language=args.language)
    log("story %s sentences=%d lang=%s voice=%s" % (
        args.story_index, len(sents), args.language, voice))

    # 1) per-sentence TTS -> exact durations, one sentence at a time
    durations, srt_entries, audio_files = [], [], []
    cursor = 0.0
    for i, s in enumerate(sents):
        mp3 = work / ("audio_%02d.mp3" % i)
        hint = work / ("audio_%02d.txt" % i)
        # Reuse cached audio only when the sentence text is unchanged.
        cache_ok = (mp3.exists() and mp3.stat().st_size > 0 and hint.exists()
                    and hint.read_text(encoding="utf-8") == s["text"])
        d = probe_duration(mp3) if cache_ok else 0.0
        if d <= 0:
            d = asyncio.run(tts_sentence(s["text"], mp3, voice=voice))
            hint.write_text(s["text"], encoding="utf-8")
        if d <= 0:
            raise RuntimeError("tts produced empty audio for sentence %d" % (i + 1))
        audio_files.append(mp3)
        srt_entries.append((cursor, cursor + d, s["text"]))
        durations.append(d)
        cursor += d
        log("  tts %d/%d: %.2fs" % (i + 1, len(sents), d))
    total_audio = cursor

    concat_list = work / "audio_list.txt"
    concat_list.write_text(
        "".join("file '%s'\n" % p.as_posix() for p in audio_files), encoding="utf-8"
    )
    audio_all = story_dir / "audio.mp3"
    run([str(FFMPEG), "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
         "-c", "copy", str(audio_all)])

    srt = story_dir / "subtitle.srt"
    srt.write_text(
        "".join("%d\n%s --> %s\n%s\n\n" % (i + 1, srt_time(a), srt_time(b), txt)
                for i, (a, b, txt) in enumerate(srt_entries)),
        encoding="utf-8",
    )
    log("timeline total %.2fs, subtitle written" % total_audio)

    # 2) per-sentence still image; upgrade selected sentences to CogVideoX
    # image-to-video. Any failure falls back to the proven zoompan path.
    try:
        video_ratio = max(0.0, min(1.0, float(args.video_ratio or 0)))
    except (TypeError, ValueError):
        video_ratio = 0.0
    video_indices = video_sentence_indices(len(sents), video_ratio)
    log("video-ratio=%.2f -> %d/%d sentences use CogVideoX" % (
        video_ratio, len(video_indices), len(sents)))

    clips = []
    for i, s in enumerate(sents):
        png = work / ("img_%02d.png" % i)
        hint = work / ("term_%02d.txt" % i)
        cached = png.exists() and hint.exists() and hint.read_text(encoding="utf-8") == s["term"]
        ok = True if cached else gen_image(s["term"], png, args.size)
        if not ok:
            log("  image failed for sentence %d, reusing previous" % (i + 1))
            prev = work / ("img_%02d.png" % (i - 1))
            if i > 0 and prev.exists():
                png.write_bytes(prev.read_bytes())
            else:
                run([str(FFMPEG), "-y", "-f", "lavfi", "-i",
                     "color=c=0x1a1a24:s=%dx%d:d=1" % (W, H),
                     "-frames:v", "1", "-update", "1", str(png)])
        hint.write_text(s["term"], encoding="utf-8")
        d = durations[i]
        clip = work / ("clip_%02d.mp4" % i)
        made_video = False
        if i in video_indices:
            raw = work / ("video_%02d_raw.mp4" % i)
            try:
                made_video = gen_video_clip(
                    s["term"], png, raw, clip, d, W, H, FFMPEG,
                    language=args.language, aspect=args.aspect,
                    on_status=lambda msg: log("  video %d/%d: %s" % (i + 1, len(sents), msg)),
                )
            except Exception as exc:
                log("  video failed for sentence %d (%s); falling back to zoompan"
                    % (i + 1, str(exc)[:160]))
        if not made_video:
            frames = max(24, int(round(d * 24)))
            vf = ("scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
                  "zoompan=z='min(zoom+0.0008,1.12)':d=%d:s=%dx%d:fps=24"
                  % (W, H, W, H, frames, W, H))
            run([str(FFMPEG), "-y", "-loop", "1", "-i", str(png), "-vf", vf,
                 "-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-r", "24", str(clip)])
        clips.append(clip)
        log("  scene %d/%d done (%.2fs, %s)" % (
            i + 1, len(sents), d, "AI视频" if made_video else "静态图推近"))

    vlist = work / "video_list.txt"
    vlist.write_text(
        "".join("file '%s'\n" % p.as_posix() for p in clips), encoding="utf-8"
    )
    combined = story_dir / "combined.mp4"
    run([str(FFMPEG), "-y", "-f", "concat", "-safe", "0", "-i", str(vlist),
         "-c", "copy", str(combined)])

    # cwd=story_dir and relative SRT name: avoids libass parsing a Windows path
    # containing Chinese characters and a drive colon.
    font = str(config.SUBTITLE_FONT).replace("'", "\\'")
    sub_filter = (
        "subtitles=subtitle.srt:"
        "force_style='FontName=%s,Fontsize=22,Outline=2,Shadow=0,Alignment=2,MarginV=28'"
        % font
    )
    run([str(FFMPEG), "-y", "-i", str(combined), "-i", str(audio_all),
         "-vf", sub_filter, "-c:v", "libx264", "-preset", "fast",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out_path)],
        cwd=str(story_dir))
    llm.write_usage_snapshot(story_dir.parent / "usage.json")
    log("FINAL " + str(out_path))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("ERROR %s: %s" % (type(e).__name__, str(e)[:400]))
        raise
