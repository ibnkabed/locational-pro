"""Builds the demo video from the window screenshots (tools/demo_shots.mjs): captions, crossfades and
a music track composed here and rendered with FluidSynth. No narration.

    python tools/make_video.py        ->  video/demo.mp4, video/poster.jpg
Needs ffmpeg on PATH and FluidSynth with the GeneralUser GS soundfont.
"""
from __future__ import annotations

import os
import struct
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
STILLS, OUT, WORK = ROOT / "video" / "stills", ROOT / "video", ROOT / "video" / "work"
W, H, FPS, FADE = 1920, 1080, 30, 0.6
BG_TOP, BG_BOTTOM = (11, 18, 32), (17, 28, 52)
WHITE, MUTED, BLUE = (238, 243, 251), (159, 176, 204), (10, 132, 255)
FONTS = Path(r"C:\Windows\Fonts")
FLUID = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "FluidSynth"

SCENES = [   # still (None = card), seconds, label, title, text
    (None, 3.6, "", "Locational Pro", "Set your phone's location from your PC\niPhone and Android"),
    ("01-paired", 4.6, "STEP 1 · PAIR", "Pair your phone once", "iPhone or Android. Connect it by cable one time; after that it is reached over Wi-Fi."),
    ("03-results", 4.2, "STEP 2 · FIND", "Search any place", "Type a name, paste coordinates or a Google Maps link, or click the map."),
    ("04-picked", 4.0, "STEP 2 · FIND", "Check it on the map", "Nothing moves until you press Go."),
    ("05-moved", 5.0, "STEP 3 · GO", "Press Go. The phone is there.", "The whole phone reports the new location, in every app."),
    ("06-phones", 4.4, "IPHONE AND ANDROID", "Every phone you test on", "Saved phones stay in the list. Pick one and it is the one that moves."),
    ("07-tokyo", 4.6, "ANDROID", "The same on Android", "Android 12 or later, through USB debugging. Nothing is installed on the phone."),
    ("08-favorites", 4.4, "FAVORITES", "Places save themselves", "Pin the one you test most and go there with one press."),
    ("09-restored", 4.6, "STEP 4 · RESTORE", "One click brings the real location back", "Nothing of the simulated location is left on the phone."),
    ("13-phoneapp", 4.8, "INCLUDED", "The Locational app on the phone", "Locational Pro installs it on your iPhone or Android phone. It works while your subscription is active."),
    ("10-subscribe", 4.4, "PRICING", "One hour free", "Then $5 a month for iPhone and Android. Cancel any time."),
    ("12-licensed", 4.2, "PRICING", "One key, one PC", "Paste the key from your receipt and keep working."),
    (None, 4.6, "", "Locational Pro", "A developer tool for testing location-based apps\niPhone: iOS 17.4 or later · iPhone XS, XR and newer\nAndroid: Android 12 or later"),
]

def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


def background() -> Image.Image:
    img = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        draw.line([(0, y), (W, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
    return img


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, width: int) -> list[str]:
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            trial = (line + " " + word).strip()
            if draw.textlength(trial, font=fnt) <= width:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def rounded(img: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, img.width - 1, img.height - 1], radius, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def scene_frame(still: str, label: str, title: str, text: str) -> Image.Image:
    img = background()
    shot = Image.open(STILLS / f"{still}.png").convert("RGB")
    height = 940
    shot = rounded(shot.resize((round(shot.width * height / shot.height), height), Image.LANCZOS), 30)
    x, y = W - shot.width - 190, (H - height) // 2
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([x - 6, y + 22, x + shot.width + 6, y + height + 40], 40, fill=(0, 0, 0, 170))
    img.paste(shadow.filter(ImageFilter.GaussianBlur(38)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(38)))
    img.paste(shot, (x, y), shot)
    ImageDraw.Draw(img).rounded_rectangle([x, y, x + shot.width - 1, y + height - 1], 30, outline=(34, 48, 77), width=2)
    draw = ImageDraw.Draw(img)
    left, width = 150, x - 150 - 110
    title_font, text_font, label_font = font("seguisb.ttf", 74), font("segoeui.ttf", 36), font("segoeuib.ttf", 26)
    title_lines, text_lines = wrap(draw, title, title_font, width), wrap(draw, text, text_font, width)
    block = 52 + len(title_lines) * 90 + 26 + len(text_lines) * 52
    top = (H - block) // 2
    draw.text((left, top), label, font=label_font, fill=BLUE)
    top += 52
    for line in title_lines:
        draw.text((left, top), line, font=title_font, fill=WHITE)
        top += 90
    top += 26
    for line in text_lines:
        draw.text((left, top), line, font=text_font, fill=MUTED)
        top += 52
    return img


def card_frame(title: str, text: str) -> Image.Image:
    img = background()
    draw = ImageDraw.Draw(img)
    icon = rounded(Image.open(ROOT / "app" / "assets" / "app-1024.png").convert("RGB").resize((230, 230), Image.LANCZOS), 52)
    img.paste(icon, ((W - 230) // 2, 250), icon)
    name_font, text_font = font("seguisb.ttf", 96), font("segoeui.ttf", 40)
    first, second = "Locational ", "Pro"
    total = draw.textlength(first + second, font=name_font)
    x = (W - total) // 2
    draw.text((x, 520), first, font=name_font, fill=WHITE)
    draw.text((x + draw.textlength(first, font=name_font), 520), second, font=name_font, fill=BLUE)
    top = 670
    for line in text.split("\n"):
        draw.text(((W - draw.textlength(line, font=text_font)) // 2, top), line, font=text_font, fill=MUTED)
        top += 60
    return img


# ---------- music: a calm loop, written as MIDI and rendered with FluidSynth ----------
def varlen(value: int) -> bytes:
    out = [value & 0x7F]
    while value > 0x7F:
        value >>= 7
        out.insert(0, (value & 0x7F) | 0x80)
    return bytes(out)


def midi(seconds: float, bpm: int = 92) -> bytes:
    tpq = 480
    bar = tpq * 4
    bars = int(seconds / (60 / bpm * 4)) + 1
    chords = [(57, 60, 64, 67), (53, 57, 60, 64), (48, 52, 55, 62), (55, 59, 62, 66)]   # Am7, Fmaj7, Cadd9, Gmaj7
    events: list[tuple[int, bytes]] = [(0, b"\xff\x51\x03" + struct.pack(">I", 60_000_000 // bpm)[1:]),
                                       (0, bytes([0xC0, 89])), (0, bytes([0xC1, 4])), (0, bytes([0xC2, 33])),
                                       (0, bytes([0xB0, 7, 78])), (0, bytes([0xB1, 7, 96])), (0, bytes([0xB2, 7, 88])),
                                       (0, bytes([0xB0, 91, 70])), (0, bytes([0xB1, 91, 60]))]

    def note(ch: int, key: int, start: int, length: int, vel: int) -> None:
        events.append((start, bytes([0x90 | ch, key, vel])))
        events.append((start + length, bytes([0x80 | ch, key, 0])))

    for b in range(bars):
        chord, t0 = chords[b % 4], b * bar
        for key in chord:                                   # pad: the whole bar
            note(0, key, t0, bar - 20, 46)
        if b >= 2:                                          # electric piano: an eighth-note arpeggio
            pattern = [0, 2, 1, 3, 2, 1, 3, 2] if b % 2 == 0 else [0, 1, 2, 3, 1, 2, 3, 1]
            for i, idx in enumerate(pattern):
                note(1, chord[idx] + 12, t0 + i * 240, 220, 58 + (10 if i % 4 == 0 else 0))
        if b >= 4:                                          # bass: root, then a pickup
            note(2, chord[0] - 24, t0, tpq * 3 - 20, 72)
            note(2, chord[0] - 24, t0 + tpq * 3 + 240, 220, 60)
        if b >= 6:                                          # light percussion
            for beat in range(4):
                note(9, 42, t0 + beat * tpq + 240, 100, 34)
                if beat in (0, 2):
                    note(9, 36, t0 + beat * tpq, 100, 58)
            note(9, 37, t0 + tpq, 100, 44)
            note(9, 37, t0 + 3 * tpq, 100, 44)
    events.sort(key=lambda e: (e[0], e[1][0] & 0xF0 == 0x90))
    track, now = b"", 0
    for tick, data in events:
        track += varlen(tick - now) + data
        now = tick
    track += b"\x00\xff\x2f\x00"
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, tpq) + b"MTrk" + struct.pack(">I", len(track)) + track


def run(args: list[str]) -> None:
    subprocess.run(args, check=True, capture_output=True)


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, (still, seconds, label, title, text) in enumerate(SCENES):
        frame = card_frame(title, text) if still is None else scene_frame(still, label, title, text)
        path = WORK / f"scene-{i:02d}.png"
        frame.save(path)
        frames.append((path, seconds))
    frames_total = sum(s for _, s in frames) + FADE
    Image.open(frames[4][0]).convert("RGB").save(OUT / "poster.jpg", quality=88)

    (WORK / "music.mid").write_bytes(midi(frames_total + 4))
    run([str(FLUID / "bin" / "fluidsynth.exe"), "-ni", "-g", "0.7", "-r", "48000", "-F", str(WORK / "music.wav"),
         str(FLUID / "soundfonts" / "GeneralUser-GS.sf2"), str(WORK / "music.mid")])

    args = ["ffmpeg", "-y", "-loglevel", "error"]
    for path, seconds in frames:
        args += ["-loop", "1", "-framerate", str(FPS), "-t", f"{seconds + FADE:.2f}", "-i", str(path)]
    args += ["-i", str(WORK / "music.wav")]
    # Every input lasts its scene plus one fade, so transition i starts at the sum of the scenes before it.
    chain, last, offset = [], "0:v", 0.0
    for i in range(1, len(frames)):
        offset += frames[i - 1][1]
        chain.append(f"[{last}][{i}:v]xfade=transition=fade:duration={FADE}:offset={offset:.2f}[v{i}]")
        last = f"v{i}"
    audio = len(frames)
    chain.append(f"[{last}]format=yuv420p,fade=t=in:st=0:d=0.6,fade=t=out:st={frames_total - 0.8:.2f}:d=0.8[v]")
    chain.append(f"[{audio}:a]atrim=0:{frames_total:.2f},afade=t=in:st=0:d=1.2,afade=t=out:st={frames_total - 2.5:.2f}:d=2.5,volume=0.85[a]")
    args += ["-filter_complex", ";".join(chain), "-map", "[v]", "-map", "[a]", "-t", f"{frames_total:.2f}",
             "-c:v", "libx264", "-preset", "slow", "-crf", "20", "-r", str(FPS), "-c:a", "aac", "-b:a", "160k",
             "-movflags", "+faststart", str(OUT / "demo.mp4")]
    subprocess.run(args, check=True)
    print(f"{OUT / 'demo.mp4'}  {frames_total:.1f}s  {(OUT / 'demo.mp4').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
