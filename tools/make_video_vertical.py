"""Builds the vertical (9:16) version of the demo video for TikTok, Reels and Shorts, from the same
window screenshots, scenes and music as tools/make_video.py. Everything sits inside the safe area: below
TikTok's top bar (search and tabs hid the first lines of the first upload, owner 2026-12-13), above its
caption and clear of its right-hand buttons.

    python tools/make_video_vertical.py   ->  video/demo-vertical.mp4
Needs ffmpeg on PATH and FluidSynth with the GeneralUser GS soundfont.
"""
from __future__ import annotations

import subprocess

from PIL import Image, ImageDraw, ImageFilter

import make_video as mv

W, H = 1080, 1920
SAFE_TOP = 340              # TikTok's status, search and tab bars cover what is above
SAFE_BOTTOM = 1400          # its caption, music line and progress bar cover what is below
SAFE_RIGHT = W - 170        # its like, comment, save and share buttons cover the right edge
SIDE = 80
MID = (SIDE + SAFE_RIGHT) // 2

SCENES = [   # still (None = card), seconds, label, title, text
    (None, 3.0, "", "Locational Pro", "Set your phone's location\nfrom your PC\niPhone and Android"),
    ("01-paired", 3.8, "STEP 1 · PAIR", "Pair your phone once", "By cable one time. After that, over Wi-Fi."),
    ("03-results", 3.6, "STEP 2 · FIND", "Search any place", "A name, coordinates, a Google Maps link, or the map."),
    ("05-moved", 4.4, "STEP 3 · GO", "Press Go. The phone is there.", "Every app on the phone sees the new location."),
    ("07-tokyo", 3.8, "ANDROID", "The same on Android", "Android 12 or later. Nothing installed on the phone."),
    ("08-favorites", 3.4, "FAVORITES", "Places save themselves", "Go back to the one you test most with one press."),
    ("09-restored", 4.0, "STEP 4 · RESTORE", "One click brings the real location back", "Nothing of the simulated location is left."),
    ("13-phoneapp", 4.2, "INCLUDED", "The Locational app on the phone", "Installed on your iPhone or Android phone with the subscription."),
    (None, 4.4, "", "Locational Pro", "For developers testing\nlocation-based apps\n\nOne hour free\nlocational-pro.pages.dev"),
]


def background() -> Image.Image:
    img = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        draw.line([(0, y), (W, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(mv.BG_TOP, mv.BG_BOTTOM)))
    return img


def scene_frame(still: str, label: str, title: str, text: str) -> Image.Image:
    img = background()
    draw = ImageDraw.Draw(img)
    width = SAFE_RIGHT - SIDE
    title_font, text_font, label_font = mv.font("seguisb.ttf", 66), mv.font("segoeui.ttf", 38), mv.font("segoeuib.ttf", 28)
    title_lines, text_lines = mv.wrap(draw, title, title_font, width), mv.wrap(draw, text, text_font, width)
    top = SAFE_TOP
    draw.text((SIDE, top), label, font=label_font, fill=mv.BLUE)
    top += 54
    for line in title_lines:
        draw.text((SIDE, top), line, font=title_font, fill=mv.WHITE)
        top += 78
    top += 18
    for line in text_lines:
        draw.text((SIDE, top), line, font=text_font, fill=mv.MUTED)
        top += 52
    shot = Image.open(mv.STILLS / f"{still}.png").convert("RGB")
    y = top + 44
    height = SAFE_BOTTOM - y
    if shot.width * height / shot.height > width:
        height = round(width * shot.height / shot.width)
    shot = mv.rounded(shot.resize((round(shot.width * height / shot.height), height), Image.LANCZOS), 30)
    x = MID - shot.width // 2
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([x - 6, y + 22, x + shot.width + 6, y + height + 40], 40, fill=(0, 0, 0, 170))
    blurred = shadow.filter(ImageFilter.GaussianBlur(38))
    img.paste(blurred, (0, 0), blurred)
    img.paste(shot, (x, y), shot)
    ImageDraw.Draw(img).rounded_rectangle([x, y, x + shot.width - 1, y + height - 1], 30, outline=(34, 48, 77), width=2)
    return img


def card_frame(title: str, text: str) -> Image.Image:
    img = background()
    draw = ImageDraw.Draw(img)
    size = 240
    icon = mv.rounded(Image.open(mv.ROOT / "app" / "assets" / "app-1024.png").convert("RGB").resize((size, size), Image.LANCZOS), 54)
    img.paste(icon, (MID - size // 2, SAFE_TOP + 40), icon)
    name_font, text_font = mv.font("seguisb.ttf", 96), mv.font("segoeui.ttf", 44)
    first, second = "Locational ", "Pro"
    x = MID - draw.textlength(first + second, font=name_font) // 2
    draw.text((x, SAFE_TOP + 320), first, font=name_font, fill=mv.WHITE)
    draw.text((x + draw.textlength(first, font=name_font), SAFE_TOP + 320), second, font=name_font, fill=mv.BLUE)
    top = SAFE_TOP + 480
    for line in text.split("\n"):
        colour = mv.BLUE if "." in line and " " not in line else mv.MUTED
        draw.text((MID - draw.textlength(line, font=text_font) // 2, top), line, font=text_font, fill=colour)
        top += 60
    assert top <= SAFE_BOTTOM, "card text runs into the caption area"
    return img


def main() -> None:
    work = mv.WORK / "vertical"
    work.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, (still, seconds, label, title, text) in enumerate(SCENES):
        frame = card_frame(title, text) if still is None else scene_frame(still, label, title, text)
        path = work / f"scene-{i:02d}.png"
        frame.save(path)
        frames.append((path, seconds))
    total = sum(s for _, s in frames) + mv.FADE

    (work / "music.mid").write_bytes(mv.midi(total + 4))
    mv.run([str(mv.FLUID / "bin" / "fluidsynth.exe"), "-ni", "-g", "0.7", "-r", "48000", "-F", str(work / "music.wav"),
            str(mv.FLUID / "soundfonts" / "GeneralUser-GS.sf2"), str(work / "music.mid")])

    out = mv.OUT / "demo-vertical.mp4"
    args = ["ffmpeg", "-y", "-loglevel", "error"]
    for path, seconds in frames:
        args += ["-loop", "1", "-framerate", str(mv.FPS), "-t", f"{seconds + mv.FADE:.2f}", "-i", str(path)]
    args += ["-i", str(work / "music.wav")]
    chain, last, offset = [], "0:v", 0.0
    for i in range(1, len(frames)):
        offset += frames[i - 1][1]
        chain.append(f"[{last}][{i}:v]xfade=transition=fade:duration={mv.FADE}:offset={offset:.2f}[v{i}]")
        last = f"v{i}"
    chain.append(f"[{last}]format=yuv420p,fade=t=in:st=0:d=0.4,fade=t=out:st={total - 0.8:.2f}:d=0.8[v]")
    chain.append(f"[{len(frames)}:a]atrim=0:{total:.2f},afade=t=in:st=0:d=0.8,afade=t=out:st={total - 2:.2f}:d=2,volume=0.85[a]")
    args += ["-filter_complex", ";".join(chain), "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}",
             "-c:v", "libx264", "-preset", "slow", "-crf", "20", "-r", str(mv.FPS), "-c:a", "aac", "-b:a", "160k",
             "-movflags", "+faststart", str(out)]
    subprocess.run(args, check=True)
    print(f"{out}  {total:.1f}s  {out.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
