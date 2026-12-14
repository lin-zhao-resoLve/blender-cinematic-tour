"""Encode a color-managed movie and a local download page. No network calls."""

import hashlib
import html
import json
import subprocess as sp
import tempfile
import os
from pathlib import Path

import cv2 as cv
import numpy as np

from finish import frames


def smooth(x):
    t = min(1.0, max(0.0, x))
    return t * t * (3 - 2 * t)


def still(path, image):
    if not cv.imwrite(str(path), image, [cv.IMWRITE_JPEG_QUALITY, 94]):
        raise OSError(f"Could not write {path}")


def read_overlay(path, size):
    plate = cv.imread(str(path), cv.IMREAD_UNCHANGED)
    if plate is None or plate.ndim != 3 or plate.shape[2] != 4 or plate.dtype != np.uint8:
        raise ValueError(f"Expected an 8-bit RGBA overlay at {path}")
    if plate.shape[:2] != size[::-1]:
        plate = cv.resize(plate, size, interpolation=cv.INTER_AREA)
    return plate[:, :, :3].astype("f"), plate[:, :, 3:4].astype("f") / 255.0


def source_paths(take, size):
    # For the HD master, area-sample the 4K negatives before estimating the HD flow.
    if take["job"]["width"] == size[0]:
        return take["paths"]
    out = []
    for path in take["paths"]:
        frame = cv.imread(str(path))
        if frame is None:
            raise ValueError(f"Cannot open {path}")
        scaled = path.with_name(f"w{size[0]}-{path.name}")
        if not cv.imwrite(str(scaled), cv.resize(frame, size, interpolation=cv.INTER_AREA)):
            raise OSError(f"Cannot write {scaled}")
        out.append(scaled)
    return out


def film_frames(plan, args, stage, native=False):
    size = plan["size"]
    for pos, take in enumerate(plan["takes"]):
        print(f"Finishing {take['name']} at {size[0]} × {size[1]}", flush=True)
        paths = source_paths(take, size)
        title = None
        if take["overlay"] and not native and not args.clay and args.mode != "smoke":
            title = read_overlay(take["overlay"], size)
        n = len(paths)
        fade = min(n, plan["fade_out"]) if pos + 1 == len(plan["takes"]) and args.mode != "smoke" else 0
        for k, image in enumerate(frames(paths, take["look"], not args.no_stabilize)):
            if image.shape[:2] != size[::-1]:
                raise ValueError(f"Wrong resolution for {paths[k]}")
            if k == n // 2 and not native:
                if not pos:
                    still(stage / "poster.jpg", image)
                still(
                    stage / f"still{pos}.jpg",
                    cv.resize(
                        image, (480, round(480 * size[1] / size[0])), interpolation=cv.INTER_AREA
                    ),
                )
            if title:
                t = (k + 0.5) / n
                alpha = title[1] * smooth((min(t, 1 - t) - 0.025) * 11.5)
                image = image + (title[0] - image) * alpha
            if fade and k >= n - fade:
                image = image * smooth((n - k - 0.5) / fade)
            if image.dtype != np.uint8:
                image = np.uint8(np.clip(image + 0.5, 0, 255))
            yield np.ascontiguousarray(image)


def audio_options(plan):
    """Join each soundtrack on the original edit timeline, even for a reordered subset."""
    if not plan["audio"]:
        return ["-an"]
    fps = plan["fps"]
    shots = plan["takes"]
    cmd, filters, mixed = [], [], []
    for i, path in enumerate(plan["audio"], 1):
        cmd.extend(["-i", str(path)])
        labels = "".join(f"[s{i}_{j}]" for j in range(len(shots)))
        filters.append(f"[{i}:a:0]aresample=48000,apad,asplit={len(shots)}{labels}")
        for j, shot in enumerate(shots):
            filters.append(
                f"[s{i}_{j}]atrim=start_sample={round(shot['offset'] * 48000 / fps)}:"
                f"end_sample={round((shot['offset'] + shot['count']) * 48000 / fps)},asetpts=PTS-STARTPTS[a{i}_{j}]"
            )
        labels = "".join(f"[a{i}_{j}]" for j in range(len(shots)))
        filters.append(f"{labels}concat=n={len(shots)}:v=0:a=1[track{i}]")
        mixed.append(f"[track{i}]")
    duration = sum(t["count"] for t in shots) / fps
    fade = min(0.6, duration * 0.12)
    filters.append(
        "".join(mixed) + f"amix=inputs={len(mixed)}:normalize=0,volume=-0.4dB,"
        f"afade=t=out:st={duration - fade}:d={fade}[mix]"
    )
    return cmd + [
        "-filter_complex",
        ";".join(filters),
        "-map",
        "0:v:0",
        "-map",
        "[mix]",
        "-c:a",
        "aac",
        "-b:a",
        "256k",
    ]


def encode(plan, args, output, native=False):
    w, h = plan["size"]
    fps = plan["fps"]
    count = sum(t["count"] for t in plan["takes"])
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pixel_format",
        "bgr24",
        "-video_size",
        f"{w}x{h}",
        "-framerate",
        str(fps),
        "-i",
        "pipe:0",
    ]
    cmd += audio_options(plan)
    cmd += [
        "-vf",
        "scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-c:v",
        "libx264",
        "-crf",
        "13" if args.mode == "final" else "17",
        "-threads",
        "6",
        "-preset",
        "slow" if args.mode == "final" else "fast",
        "-g",
        str(4 * fps),
        "-metadata",
        "title=" + plan["title"],
        "-metadata",
        "comment=" + plan["credits"],
        "-t",
        str(count / fps),
        "-movflags",
        "+faststart",
        str(output),
    ]
    with sp.Popen(cmd, stdin=sp.PIPE) as proc:
        try:
            for image in film_frames(plan, args, output.parent, native):
                proc.stdin.write(image.data)
            proc.stdin.close()
            if proc.wait():
                raise RuntimeError("FFmpeg encoding failed")
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            raise
    return verify(output, (w, h), count, fps, bool(plan["audio"]))


def verify(file, size, count, fps, has_audio):
    info = json.loads(
        sp.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(file)])
    )
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    if video["codec_name"] != "h264" or (video["width"], video["height"]) != size:
        raise ValueError("Unexpected output codec or dimensions")
    if any(s["codec_type"] == "audio" for s in info["streams"]) != has_audio:
        raise ValueError("Output audio configuration does not match the plan")
    data = sp.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=pts_time",
            "-of",
            "json",
            str(file),
        ]
    )
    ts = sorted(float(p["pts_time"]) for p in json.loads(data)["packets"])
    if len(ts) != count or any(abs(t - i / fps) > 2e-6 for i, t in enumerate(ts)):
        raise ValueError("Missing, duplicated or unevenly timed frames")
    sp.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(file), "-f", "null", "-"], check=True)
    digest = hashlib.sha256()
    with file.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            digest.update(chunk)
    return dict(
        file=file.name,
        frames=count,
        fps=fps,
        size=size,
        seconds=count / fps,
        audio=has_audio,
        bytes=file.stat().st_size,
        sha256=digest.hexdigest(),
    )


def page(title, results, mode):
    main = results[0]
    links = []
    for i, film in enumerate(results):
        name = (
            "下载完整影片"
            if not i and mode == "final"
            else "下载预览"
            if not i
            else "下载原生分辨率片段"
        )
        w, h = film["size"]
        n = film["bytes"]
        units = f"{n / 1000:.1f} KB" if n < 1000000 else f"{n / 1e6:.1f} MB"
        links.append(
            f'<a class="movie" href="{film["file"]}" download><b>{name}</b>'
            f"<span>{w} × {h}　{film['seconds']:.2f} 秒　{units}</span></a>"
        )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f8f6f0;color:#232524;font:16px/1.6 system-ui,sans-serif}}
main{{width:min(94%,1020px);margin:5vh auto}}header{{color:#96213a;letter-spacing:.15em;font-size:13px}}
h1{{font:clamp(26px,4vw,48px)/1.15 Georgia,serif;margin:.4em 0 .65em}}video{{width:100%;max-height:65vh;background:#171818}}
a{{color:inherit;text-underline-offset:4px}}.movie{{display:flex;gap:10px;align-items:center;justify-content:space-between;
padding:14px 20px;color:#fff;background:#91233b;text-decoration:none;flex-wrap:wrap;margin:12px 0;border-radius:5px}}
.movie:hover{{background:#76152c}}.movie span{{font-size:14px}}footer{{display:flex;gap:24px;flex-wrap:wrap;margin:20px 0}}
</style></head><body><main><header>BLENDER　/　CYCLES　·　{main["fps"]} FPS　·　{mode.upper()}</header>
<h1>{html.escape(title)}</h1><video controls playsinline preload="metadata" poster="poster.jpg" src="tour.mp4"></video>
{"".join(links)}<footer><a href="contact.jpg">查看各镜头</a><a href="report.json">查看文件校验信息</a></footer></main></body></html>"""


def write_offline(path, stage, results, markup):
    """Stream files as Base64, avoiding a second in-memory copy of the movie in Python."""
    import base64

    files = {r["file"]: "video/mp4" for r in results}
    files.update(
        {"poster.jpg": "image/jpeg", "contact.jpg": "image/jpeg", "report.json": "application/json"}
    )
    # All keys are generated filenames. User-provided titles stay escaped in HTML.
    for key in files:
        markup = markup.replace(f'href="{key}"', f'data-file="{key}"')
    markup = markup.replace('poster="poster.jpg" src="tour.mp4"', "")
    with path.open("wb") as stream:
        stream.write(markup.split("</body>")[0].encode())
        for file, mime in files.items():
            stream.write(
                f'<script type="application/octet-stream" data-media="{file}" data-kind="{mime}">'.encode()
            )
            with (stage / file).open("rb") as f:
                for block in iter(lambda: f.read(3 * 262144), b""):
                    stream.write(base64.b64encode(block))
            stream.write(b"</script>")
        stream.write(b"""<script>
const urls=new Map();
for (const node of document.querySelectorAll('script[data-media]')) {
  const data=node.textContent, parts=[];
  for (let i=0;i<data.length;i+=65536) {
    const raw=atob(data.slice(i,i+65536)), bytes=new Uint8Array(raw.length);
    for(let j=0;j<raw.length;j++)bytes[j]=raw.charCodeAt(j);
    parts.push(bytes);
  }
  urls.set(node.dataset.media,URL.createObjectURL(new Blob(parts,{type:node.dataset.kind})));
  node.remove();
}
for(const a of document.querySelectorAll('a[data-file]')){
  a.href=urls.get(a.dataset.file);
  if(a.hasAttribute('download'))a.download=a.dataset.file;
}
const v=document.querySelector('video');
v.poster=urls.get('poster.jpg');
v.src=urls.get('tour.mp4');
</script></body></html>""")


def publish(out, plan, args):
    with tempfile.TemporaryDirectory(dir=out / ".tour-cache") as tmp:
        stage = Path(tmp)
        results = [encode(plan, args, stage / "tour.mp4")]
        for take in plan["takes"]:
            job = take["job"]
            if job["width"] > plan["size"][0]:
                native = dict(
                    plan,
                    takes=[take],
                    size=(job["width"], job["height"]),
                    audio=plan["audio"][-1:],
                    fade_out=0,
                )
                results.append(encode(native, args, stage / f"native-{take['number']:02}.mp4", True))
        thumbs = [cv.imread(str(stage / f"still{i}.jpg")) for i in range(len(plan["takes"]))]
        cols = min(2, len(thumbs))
        if len(thumbs) % cols:
            thumbs.append(np.zeros_like(thumbs[0]))
        still(
            stage / "contact.jpg",
            np.vstack([np.hstack(thumbs[j : j + cols]) for j in range(0, len(thumbs), cols)]),
        )
        report = dict(
            mode=args.mode,
            clay=args.clay,
            temporal=not args.no_stabilize,
            files=results,
            shots=[
                dict(
                    name=t["name"],
                    first=t["job"]["frames"][0],
                    count=t["count"],
                    samples=t["job"]["samples"],
                )
                for t in plan["takes"]
            ],
        )
        (stage / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        markup = page(plan["title"], results, args.mode)
        (stage / "index.html").write_text(markup, encoding="utf-8")
        if args.offline:
            write_offline(stage / "offline.html", stage, results, markup)
            os.replace(stage / "offline.html", out / "offline.html")
        for name in [f["file"] for f in results] + [
            "poster.jpg",
            "contact.jpg",
            "report.json",
            "index.html",
        ]:
            os.replace(stage / name, out / name)
    print(f"Verified {out / 'tour.mp4'}\nOpen {out / 'index.html'}", flush=True)
