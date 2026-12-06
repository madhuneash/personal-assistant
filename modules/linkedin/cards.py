"""Sci-fi picture cards for a LinkedIn post: a designed page with the owner's own badge images, saved as PNG.

No image model: the text is exactly what is written here, and badge files are placed unchanged (only scaled).
Rendered by the Edge already on the PC, headless, from a page that may load nothing from the network.
"""
from __future__ import annotations

import base64
import html
import os
import random
import re
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(os.path.expanduser("~")) / ".assistant"
BADGES = ROOT / "badges"
DRAFTS = ROOT / "drafts"
SIZE = 1200
MAX_BADGES = 4
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".svg": "image/svg+xml",
         ".webp": "image/webp"}
EDGE = [Path(os.environ.get(v, "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        for v in ("ProgramFiles(x86)", "ProgramFiles")]
# Windows' own PDF renderer: first page to PNG, then the plain white margin trimmed off. Paths arrive in variables.
PDF_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime, System.Drawing
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType=WindowsRuntime]
$ext = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$typed = $ext | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$plain = $ext | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Wait-Result($op, $type) { $t = $typed.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(); $t.Result }
$file = Wait-Result ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:ASSISTANT_PDF)) ([Windows.Storage.StorageFile])
$doc = Wait-Result ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
$page = $doc.GetPage(0)
$options = New-Object Windows.Data.Pdf.PdfPageRenderOptions
$options.DestinationWidth = 1600
$stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$plain.Invoke($null, @($page.RenderToStreamAsync($stream, $options))).Wait()
$image = New-Object System.Drawing.Bitmap ([System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream))
$w = $image.Width; $h = $image.Height
$left = $w; $top = $h; $right = 0; $bottom = 0
for ($y = 0; $y -lt $h; $y += 4) { for ($x = 0; $x -lt $w; $x += 4) {
    $p = $image.GetPixel($x, $y)
    if ($p.R -lt 245 -or $p.G -lt 245 -or $p.B -lt 245) {
        if ($x -lt $left) { $left = $x }; if ($x -gt $right) { $right = $x }
        if ($y -lt $top) { $top = $y }; if ($y -gt $bottom) { $bottom = $y } } } }
if ($right -gt $left -and $bottom -gt $top) {
    $left = [Math]::Max(0, $left - 12); $top = [Math]::Max(0, $top - 12)
    $area = New-Object System.Drawing.Rectangle $left, $top, ([Math]::Min($w, $right + 16) - $left), ([Math]::Min($h, $bottom + 16) - $top)
    $image = $image.Clone($area, $image.PixelFormat)
}
$image.Save($env:ASSISTANT_PNG, [System.Drawing.Imaging.ImageFormat]::Png)
'''
# name: (background, first accent, second accent, backdrop)
THEMES = {
    "nebula": ("radial-gradient(circle at 20% 15%, #3b1a78 0, transparent 45%), radial-gradient(circle at 85% 80%, "
               "#0b5f8a 0, transparent 50%), #05030f", "#7df9ff", "#d36bff", "stars"),
    "circuit": ("radial-gradient(circle at 50% 40%, #07332b 0, transparent 65%), #020a09", "#39ffb0", "#00c2ff",
                "traces"),
    "hologram": ("linear-gradient(180deg, #02040f 0, #0a1238 60%, #240a3d 100%)", "#5ce1ff", "#ff5cc8", "grid"),
}
ASK = re.compile(r"^(?:(?:ok|okay|so|hey|please|assistant|can you|could you|will you)[,]? +)*"
                 r"(?:make|create|design|draw|generate)(?: me)?(?: a| an)?(?: sci-?fi| futuristic)? linked ?-?in "
                 r"(?:card|graphic|image|picture|poster)(?:(?: about| on| for| from)? +(?P<topic>.+?))?(?:,? please)?$",
                 re.I)


def match(text: str) -> dict | None:
    m = ASK.match(" ".join(text.replace("’", "'").split()).rstrip(" .!?"))
    return m.groupdict() if m else None


def badge_files(folder: Path = BADGES) -> list:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in {*TYPES, ".pdf"})[:MAX_BADGES]


def pdf_to_png(source: Path, target: Path) -> None:
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand",
                    base64.b64encode(PDF_SCRIPT.encode("utf-16-le")).decode()],
                   env={**os.environ, "ASSISTANT_PDF": str(source.resolve()), "ASSISTANT_PNG": str(target)},
                   capture_output=True, timeout=90)
    if not target.is_file():
        raise OSError(f"could not read {source.name}")


def _backdrop(kind: str, a: str, b: str) -> str:
    rng = random.Random(kind)  # the same picture every time for a theme
    parts = []
    if kind == "stars":
        for _ in range(260):
            parts.append(f'<circle cx="{rng.randrange(SIZE)}" cy="{rng.randrange(SIZE)}" r="{rng.choice((1, 1, 2, 3))}" '
                         f'fill="#fff" opacity="{rng.uniform(.2, .9):.2f}"/>')
        for radius, colour in ((430, a), (520, b)):
            parts.append(f'<ellipse cx="600" cy="640" rx="{radius}" ry="{radius // 3}" fill="none" stroke="{colour}" '
                         'stroke-width="2" opacity=".45" transform="rotate(-14 600 640)"/>')
    elif kind == "traces":
        for _ in range(55):
            x, y = rng.randrange(0, SIZE, 40), rng.randrange(0, SIZE, 40)
            x2, y2 = x + rng.choice((-160, -80, 80, 160)), y + rng.choice((-80, 80))
            colour = rng.choice((a, b))
            parts.append(f'<path d="M{x} {y} H{x2} V{y2}" fill="none" stroke="{colour}" stroke-width="2" opacity=".3"/>'
                         f'<circle cx="{x2}" cy="{y2}" r="5" fill="{colour}" opacity=".6"/>')
    else:
        horizon = 860
        for i in range(-12, 13):
            parts.append(f'<line x1="600" y1="{horizon}" x2="{600 + i * 190}" y2="{SIZE}" stroke="{b}" opacity=".5"/>')
        for i in range(1, 12):
            y = horizon + i * i * 3
            parts.append(f'<line x1="0" y1="{y}" x2="{SIZE}" y2="{y}" stroke="{b}" opacity=".5"/>')
        parts.append(f'<circle cx="600" cy="720" r="350" fill="none" stroke="{a}" stroke-dasharray="3 14" '
                     'stroke-width="6" opacity=".6"/>')
    return (f'<svg class="back" viewBox="0 0 {SIZE} {SIZE}" xmlns="http://www.w3.org/2000/svg">'
            + "".join(parts) + "</svg>")


def page(headline: str, badges: list, theme: str = "nebula", footer: str = "") -> str:
    background, a, b, kind = THEMES[theme]
    images = ""
    for path in badges:
        data = base64.b64encode(path.read_bytes()).decode()
        images += f'<div class="panel"><img src="data:{TYPES[path.suffix.lower()]};base64,{data}" alt=""></div>'
    side = {1: 520, 2: 430, 3: 300, 4: 300}[max(1, min(len(badges), 4))]
    size = 92 if len(headline) <= 24 else 70 if len(headline) <= 44 else 52
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<style>
html,body{{margin:0;padding:0;width:{SIZE}px;height:{SIZE}px;overflow:hidden}}
.card{{position:relative;width:{SIZE}px;height:{SIZE}px;background:{background};color:#fff;
 font-family:Bahnschrift,'Segoe UI',sans-serif;text-align:center}}
.back{{position:absolute;left:0;top:0;width:{SIZE}px;height:{SIZE}px}}
.frame{{position:absolute;inset:34px;border:2px solid {a};box-shadow:0 0 24px {a},inset 0 0 24px {a}66;
 clip-path:polygon(0 0,92% 0,100% 8%,100% 100%,8% 100%,0 92%)}}
h1{{position:absolute;top:110px;left:80px;right:80px;margin:0;font-size:{size}px;letter-spacing:6px;
 text-transform:uppercase;text-shadow:0 0 18px {a},0 0 46px {b}}}
.rule{{position:absolute;top:350px;left:360px;right:360px;height:4px;background:linear-gradient(90deg,{a},{b})}}
.badges{{position:absolute;top:390px;left:60px;right:60px;bottom:150px;display:flex;flex-wrap:wrap;gap:46px;
 align-items:center;justify-content:center;align-content:center}}
.panel{{width:{side}px;height:{side}px;display:flex;align-items:center;justify-content:center;border-radius:28px;
 background:rgba(255,255,255,.07);border:2px solid {b};box-shadow:0 0 34px {b}99}}
.panel img{{max-width:86%;max-height:86%}}
.footer{{position:absolute;bottom:78px;left:80px;right:80px;font-size:30px;letter-spacing:10px;color:{a};
 text-transform:uppercase}}
</style></head><body><div class="card">{_backdrop(kind, a, b)}<div class="frame"></div>
<h1>{html.escape(headline)}</h1><div class="rule"></div><div class="badges">{images}</div>
<div class="footer">{html.escape(footer)}</div></div></body></html>"""


def screenshot(source: str, target: Path) -> None:
    edge = next((p for p in EDGE if p.is_file()), None)
    if edge is None:
        raise FileNotFoundError("Microsoft Edge was not found")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:  # own profile: never touches yours
        page_file = Path(work) / "card.html"
        page_file.write_text(source, encoding="utf-8")
        subprocess.run([str(edge), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                        "--virtual-time-budget=5000", "--run-all-compositor-stages-before-draw",
                        f"--user-data-dir={Path(work) / 'profile'}", "--force-device-scale-factor=1",
                        f"--window-size={SIZE},{SIZE}", f"--screenshot={target}", page_file.as_uri()],
                       capture_output=True, timeout=60)
    if not target.is_file():
        raise OSError("the picture was not written")


def make(headline: str, theme: str = "", badges: Path = BADGES, folder: Path = DRAFTS, footer: str = "",
         render=screenshot, convert=pdf_to_png) -> Path:
    files = badge_files(badges)
    if not files:
        raise LookupError(f"no badge images in {badges}")
    theme = theme or random.choice(list(THEMES))
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"card-{time.strftime('%Y%m%d-%H%M%S')}-{theme}.png"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        images = []
        for index, path in enumerate(files):
            if path.suffix.lower() == ".pdf":
                converted = Path(work) / f"{index}.png"
                convert(path, converted)
                path = converted
            images.append(path)
        render(page(headline, images, theme, footer), target)
    return target
