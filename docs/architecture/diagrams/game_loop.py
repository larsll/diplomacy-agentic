"""Generates docs/architecture/game-loop.png, a plain-language figure of the game loop.

It deliberately avoids AWS and frame terminology so it can be reused in blog posts and talks; the
precise state machine is described in docs/architecture/orchestration.md. Requires Pillow (not a
project dependency beyond the dev requirements) and the Liberation Sans fonts:

    python docs/architecture/diagrams/game_loop.py

Keep in sync with the season loop in docs/architecture/orchestration.md.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUTPUT = Path(__file__).resolve().parent.parent / "game-loop.png"
FONT_DIR = Path("/usr/share/fonts/truetype/liberation")

S = 2  # supersampling factor for crisp lines and text
WIDTH, HEIGHT = 780, 1130
EDGE = "#6B7280"
INK = "#111827"

MAIN_X, MAIN_W, BOX_H, GAP = 120, 330, 118, 40
SIDE_X, SIDE_W = 505, 250
SPINE_X = 62

STEPS = [
    ("1. Recap", ["A narrator summarises", "the season so far"], "#E0E7FF"),
    ("2. Negotiate", ["All 7 agents talk at once,", "in several rounds"], "#FEF3C7"),
    ("3. Submit orders", ["All 7 agents commit their", "moves in secret"], "#FEF3C7"),
    ("4. Resolve", ["A rules engine decides", "what happens"], "#D1FAE5"),
    ("5. Reflect", ["Each agent writes a", "private diary entry"], "#FEF3C7"),
    ("6. Check", ["Someone won?", "Out of budget?"], "#E0E7FF"),
]

# (index of the step it annotates, title, lines, fill)
NOTES = [
    (2, "Illegal move?", ["Ask again; if still", "wrong, the unit holds"], "#FEE2E2"),
    (3, "When needed", ["Retreats; winter", "builds and disbands"], "#F3F4F6"),
    (5, "Safety nets", ["Spending cap · stop if an", "agent keeps failing · abort"], "#F3F4F6"),
]


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / f"LiberationSans-{name}.ttf"), size * S)


def draw_box(
    d: ImageDraw.ImageDraw,
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    lines: list[str],
    fill: str,
    ink: str = INK,
) -> None:
    d.rounded_rectangle([x * S, y * S, (x + w) * S, (y + h) * S], radius=18 * S, fill=fill)
    top = y + (h - (30 + 24 * len(lines))) / 2
    d.text(((x + w / 2) * S, top * S), title, font=font("Bold", 25), fill=ink, anchor="ma")
    for i, text in enumerate(lines):
        d.text(
            ((x + w / 2) * S, (top + 32 + 24 * i) * S),
            text,
            font=font("Regular", 19),
            fill=ink,
            anchor="ma",
        )


def draw_line(d: ImageDraw.ImageDraw, points: list[tuple[float, float]], width: int = 3) -> None:
    d.line([(x * S, y * S) for x, y in points], fill=EDGE, width=width * S, joint="curve")


def draw_dashes(d: ImageDraw.ImageDraw, x1: float, x2: float, y: float) -> None:
    dash = 14 * S
    for x in range(int(x1 * S), int(x2 * S), dash * 2):
        d.line([(x, y * S), (min(x + dash, x2 * S), y * S)], fill=EDGE, width=2 * S)


def draw_arrowhead(d: ImageDraw.ImageDraw, x: float, y: float, direction: str) -> None:
    a, b = 9 * S, 7 * S
    x, y = x * S, y * S
    if direction == "down":
        d.polygon([(x, y), (x - b, y - a), (x + b, y - a)], fill=EDGE)
    else:
        d.polygon([(x, y), (x - a, y - b), (x - a, y + b)], fill=EDGE)


def draw_rotated_label(img: Image.Image, text: str, x: float, mid_y: float) -> None:
    label_font = font("Regular", 18)
    left, top, right, bottom = label_font.getbbox(text)
    tile_size = (int(right - left) + 16 * S, int(bottom - top) + 16 * S)
    tile = Image.new("RGBA", tile_size, (255, 255, 255, 0))
    ImageDraw.Draw(tile).text((8 * S, 0), text, font=label_font, fill=INK)
    tile = tile.rotate(90, expand=True)
    img.paste(tile, (int(x * S), int(mid_y * S - tile.height / 2)), tile)


def main() -> None:
    img = Image.new("RGB", (WIDTH * S, HEIGHT * S), "white")
    d = ImageDraw.Draw(img)
    centre = MAIN_X + MAIN_W / 2
    tops = [30 + i * (BOX_H + GAP) for i in range(len(STEPS))]

    for (title, lines, fill), y in zip(STEPS, tops, strict=True):
        draw_box(d, MAIN_X, y, MAIN_W, BOX_H, title, lines, fill)
    for upper, lower in zip(tops, tops[1:], strict=False):
        draw_line(d, [(centre, upper + BOX_H), (centre, lower - 4)])
        draw_arrowhead(d, centre, lower, "down")

    last_bottom = tops[-1] + BOX_H
    end_y = last_bottom + 55
    draw_box(
        d, MAIN_X + 55, end_y, MAIN_W - 110, 90, "Game over", ["Winner or draw"], "#1F2937", "white"
    )
    draw_line(d, [(centre, last_bottom), (centre, end_y - 4)])
    draw_arrowhead(d, centre, end_y, "down")
    d.text(((centre + 12) * S, (last_bottom + 13) * S), "yes", font=font("Regular", 18), fill=INK)

    # Loop back to the recap along the left edge
    check_mid, recap_mid = tops[-1] + BOX_H / 2, tops[0] + BOX_H / 2
    draw_line(
        d,
        [(MAIN_X, check_mid), (SPINE_X, check_mid), (SPINE_X, recap_mid), (MAIN_X - 4, recap_mid)],
    )
    draw_arrowhead(d, MAIN_X, recap_mid, "right")
    draw_rotated_label(img, "no: next season", SPINE_X - 32, (check_mid + recap_mid) / 2)

    for step, title, lines, fill in NOTES:
        y = tops[step]
        draw_box(d, SIDE_X, y, SIDE_W, BOX_H, title, lines, fill)
        draw_dashes(d, MAIN_X + MAIN_W + 4, SIDE_X - 4, y + BOX_H / 2)

    img.resize((WIDTH * 2, HEIGHT * 2), Image.Resampling.LANCZOS).save(OUTPUT)
    print(f"wrote {OUTPUT}")


if __name__ == "__main__":
    main()
