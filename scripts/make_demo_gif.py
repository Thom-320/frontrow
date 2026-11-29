#!/usr/bin/env python3
"""Generate crisp dark-mode animated demo GIF at assets/demo.gif."""
from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parents[1] / "assets" / "demo.gif"


def _font(size: int):
    for candidate in (
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Supplemental/Menlo.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ):
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def render() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    W, H = 840, 460
    f_title = _font(17)
    f_body = _font(14)
    f_small = _font(12)

    steps = [
        {
            "badge": "1 / 4 · Live Speech (<0.4s)",
            "left": [
                ("HEADER", "Frontrow PWA  [REC 04:12]  [Snap Board]"),
                ("MUTED", "Scratchpad: - Check spectral theorem proof"),
                ("SPEECH", "[10:14:02] (Speaker) Assume A is symmetric..."),
                ("PROV", "~[10:14:05] so every eigenvalue is real..."),
            ],
            "right": [
                ("PROMPT", "You: What did they just write on the board?"),
                ("DIM", "Waiting for board snapshot..."),
            ],
        },
        {
            "badge": "2 / 4 · Board Photo + Scratchpad",
            "left": [
                ("HEADER", "Frontrow PWA  [REC 04:18]  [Photo saved!]"),
                ("MUTED", "Scratchpad: - Check spectral theorem proof"),
                ("SPEECH", "[10:14:02] (Speaker) Assume A is symmetric..."),
                ("SPEECH", "[10:14:08] (Speaker) [Photo: p_101408_412.jpg]"),
                ("BOX", "A = Q * Lambda * Q^T   (orthogonal Q)"),
            ],
            "right": [
                ("PROMPT", "You: What did they just write on the board?"),
                ("TOOL", "> frontrow_transcript(minutes=5)"),
                ("TOOL", "> frontrow_photo(window_s=90)"),
            ],
        },
        {
            "badge": "3 / 4 · Agent Reads Image + Context",
            "left": [
                ("HEADER", "Frontrow PWA  [REC 04:24]  [Synced]"),
                ("MUTED", "Scratchpad: - Check spectral theorem proof"),
                ("SPEECH", "[10:14:08] (Speaker) [Photo: p_101408_412.jpg]"),
                ("BOX", "A = Q * Lambda * Q^T   (orthogonal Q)"),
                ("SPEECH", "[10:14:15] (You) Does Q need to be unitary?"),
            ],
            "right": [
                ("PROMPT", "You: What did they just write on the board?"),
                ("TOOL", "< image/jpeg (1600px) + +/-90s fenced speech"),
                ("AGENT", "Claude: They wrote the spectral decomposition:"),
                ("AGENT", "A = Q * Lambda * Q^T, where Q is orthogonal"),
                ("AGENT", "and Lambda holds real eigenvalues."),
            ],
        },
        {
            "badge": "4 / 4 · FTS5 Search + Granola Summary",
            "left": [
                ("HEADER", "Frontrow · Enhanced Notes Ready"),
                ("SUM", "## Summary"),
                ("SUM", "Covered spectral theorem for symmetric A."),
                ("SUM", "## Enhanced Notes"),
                ("SUM", "- Proof anchor: Q^T Q = I -> real eigenvalues"),
            ],
            "right": [
                ("PROMPT", "You: Did we mention SVD last week?"),
                ("TOOL", "> frontrow_search(query='SVD')"),
                ("AGENT", "Claude: Yes — Linear Algebra (Nov 21, 10:42):"),
                ("AGENT", '"SVD generalizes A = Q*Lambda*Q^T to'),
                ("AGENT", 'non-square matrices via U*Sigma*V^T."'),
            ],
        },
    ]

    colors = {
        "HEADER": (74, 222, 128),
        "MUTED": (148, 163, 184),
        "SPEECH": (226, 232, 240),
        "PROV": (148, 163, 184),
        "BOX": (250, 204, 21),
        "SUM": (167, 243, 208),
        "PROMPT": (248, 250, 252),
        "TOOL": (96, 165, 250),
        "AGENT": (226, 232, 240),
        "DIM": (100, 116, 139),
    }

    frames: list[Image.Image] = []
    for s in steps:
        for _ in range(2):
            img = Image.new("RGB", (W, H), (15, 20, 17))
            d = ImageDraw.Draw(img)
            # Top bar
            d.rectangle([0, 0, W, 42], fill=(22, 30, 26))
            d.text((20, 12), "frontrow — live audio, board vision & FTS5 search via MCP", fill=(74, 222, 128), font=f_title)
            d.text((W - 220, 14), s["badge"], fill=(148, 163, 184), font=f_small)

            # Left panel (capture)
            d.rounded_rectangle([16, 56, 412, H - 16], radius=12, fill=(24, 31, 27), outline=(44, 56, 48))
            y = 74
            for kind, txt in s["left"]:
                if kind == "BOX":
                    d.rounded_rectangle([28, y - 4, 398, y + 28], radius=6, fill=(38, 44, 28), outline=(250, 204, 21))
                    d.text((38, y + 4), txt, fill=colors[kind], font=f_body)
                    y += 40
                else:
                    d.text((28, y), txt, fill=colors[kind], font=f_body)
                    y += 28

            # Right panel (MCP agent)
            d.rounded_rectangle([428, 56, W - 16, H - 16], radius=12, fill=(20, 24, 33), outline=(45, 55, 72))
            d.text((442, 74), "AI Agent (Claude Code / Cursor / ChatGPT)", fill=(147, 197, 253), font=f_title)
            y = 112
            for kind, txt in s["right"]:
                d.text((442, y), txt, fill=colors[kind], font=f_body)
                y += 30

            frames.append(img)

    frames[0].save(
        OUT,
        save_all=True,
        append_images=frames[1:],
        duration=1100,
        loop=0,
        optimize=True,
    )
    print(f"Wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    render()
