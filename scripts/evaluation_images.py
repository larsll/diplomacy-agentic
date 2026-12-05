"""Generate the blog images for the evaluation summary Markdown as SVG files.

Every table in the summary (the blog post, kept outside this repo) is parsed from the Markdown so
the images cannot drift from the text.
All images are laid out for a 1200 px wide canvas with text measured from the real font, then
rasterised by `npm run export:evaluation-images` in web/ (SVG is not accepted by the blog engine).

Usage:
    python -m scripts.evaluation_images --summary PATH/TO/summary.md --output-dir DIR

The contender cards need the vendor logos, which are not vendored (they are trademarks of their
owners). Install them once with `cd web && npm install --no-save @lobehub/icons-static-svg`.
"""

import argparse
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ICONS = REPO_ROOT / "web/node_modules/@lobehub/icons-static-svg/icons"
DEFAULT_FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")

FONT_FAMILY = "DejaVu Sans"
WIDTH = 1200
FONT_SIZE = 21
ROW_HEIGHT = 52
HEADER_HEIGHT = 60
LINE_HEIGHT = 26
CELL_PAD = 9
MARGIN = 6
SMALL = 0.75

INK = "#1f2937"
MUTED = "#6b7280"
DASH = "#9ca3af"
HEADER_BG = "#1e293b"
ZEBRA = "#f8fafc"
RULE = "#e2e8f0"
GOLD = "#fde68a"
GOLD_TEXT = "#92400e"

Rgb = tuple[int, int, int]
GREEN: Rgb = (34, 160, 90)
RED: Rgb = (220, 70, 70)
BLUE: Rgb = (50, 110, 200)
ORANGE: Rgb = (235, 140, 40)
SLATE: Rgb = (100, 116, 139)
TEAL: Rgb = (20, 150, 160)

MINUS = "\u2212"
EN_DASH = "\u2013"
TROPHY = "\U0001f3c6"


class TextMeasurer:
    """Measures text widths with the same DejaVu fonts the rasteriser uses."""

    def __init__(self, font_dir: Path) -> None:
        self._regular = ImageFont.truetype(str(font_dir / "DejaVuSans.ttf"), 100)
        self._bold = ImageFont.truetype(str(font_dir / "DejaVuSans-Bold.ttf"), 100)

    def width(self, text: str, size: float, bold: bool) -> float:
        font = self._bold if bold else self._regular
        return float(font.getlength(text)) * size / 100


@dataclass(frozen=True)
class Run:
    text: str
    bold: bool = False
    scale: float = 1.0
    color: str | None = None


@dataclass(frozen=True)
class Cell:
    lines: tuple[tuple[Run, ...], ...]
    fill: str | None = None


def cell(*lines: Sequence[Run], fill: str | None = None) -> Cell:
    return Cell(tuple(tuple(line) for line in lines), fill)


def plain(text: str, color: str | None = None, bold: bool = False) -> Cell:
    return cell([Run(text, bold=bold, color=color)])


def dash() -> Cell:
    return plain(EN_DASH, color=DASH)


def tint(color: Rgb, alpha: float) -> str:
    """Blend a colour into white; alpha 1 keeps the colour, 0 gives white."""
    r, g, b = (round(255 - (255 - c) * alpha) for c in color)
    return f"#{r:02x}{g:02x}{b:02x}"


def signed(value: float, digits: int) -> str:
    return f"{value:+.{digits}f}".replace("-", MINUS)


def parse_tables(markdown: str) -> list[tuple[list[str], list[list[str]]]]:
    """Return (header, rows) for every pipe table, in document order."""
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in markdown.splitlines():
        if line.startswith("|"):
            current.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return [(t[0], t[2:]) for t in tables]


def strip_emphasis(text: str) -> str:
    return text.replace("*", "").strip()


def model_name_cell(raw: str) -> Cell:
    unscored = "unscored" in raw
    name = strip_emphasis(raw).replace(" (unscored)", "")
    runs = [Run(name, bold=True, color=MUTED if unscored else None)]
    if unscored:
        runs.append(Run("  unscored", scale=SMALL, color=MUTED))
    return cell(runs)


def value_with_detail(text: str, fill_color: Rgb) -> Cell:
    """A cell like '83% (24/29)': percentage in bold, the detail small and grey."""
    match = re.match(r"(\d+)%(?: \((.*)\))?$", text)
    if not match:
        return dash()
    runs = [Run(f"{match.group(1)}%", bold=True)]
    if match.group(2):
        runs.append(Run(f"  {match.group(2)}", scale=SMALL, color=MUTED))
    return cell(runs, fill=tint(fill_color, int(match.group(1)) / 100 * 0.6))


class TableRenderer:
    def __init__(self, measurer: TextMeasurer) -> None:
        self._measurer = measurer

    def _run_width(self, run: Run) -> float:
        return self._measurer.width(run.text, FONT_SIZE * run.scale, run.bold)

    def render(
        self,
        title: str,
        header: Sequence[str],
        rows: Sequence[Sequence[Cell]],
        aligns: str,
    ) -> str:
        """aligns has one character per column: 'l' (left) or 'c' (centre)."""
        widths = []
        for j, name in enumerate(header):
            natural = self._measurer.width(name, FONT_SIZE, True)
            for row in rows:
                for line in row[j].lines:
                    natural = max(natural, sum(self._run_width(r) for r in line))
            widths.append(natural + 2 * CELL_PAD)
        target = WIDTH - 2 * MARGIN
        if sum(widths) > target:
            raise ValueError(
                f"{title}: natural width {sum(widths) + 2 * MARGIN:.0f} exceeds {WIDTH}"
            )
        widths = [w * target / sum(widths) for w in widths]

        row_heights = [
            ROW_HEIGHT + (max(len(c.lines) for c in row) - 1) * LINE_HEIGHT for row in rows
        ]
        table_w = sum(widths)
        body_h = HEADER_HEIGHT + sum(row_heights)
        height = body_h + 2 * MARGIN

        def anchor_x(x: float, j: int) -> tuple[float, str]:
            if aligns[j] == "l":
                return x + CELL_PAD, "start"
            return x + widths[j] / 2, "middle"

        out = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height:.0f}" '
            f'viewBox="0 0 {WIDTH} {height:.0f}" role="img"><title>{escape(title)}</title>',
            '<rect width="100%" height="100%" fill="#ffffff"/>',
            f'<g font-family="{FONT_FAMILY}" font-size="{FONT_SIZE}" fill="{INK}">',
            f'<clipPath id="c"><rect x="{MARGIN}" y="{MARGIN}" width="{table_w:.1f}" '
            f'height="{body_h:.1f}" rx="10"/></clipPath><g clip-path="url(#c)">',
            f'<rect x="{MARGIN}" y="{MARGIN}" width="{table_w:.1f}" height="{HEADER_HEIGHT}" '
            f'fill="{HEADER_BG}"/>',
        ]
        x = float(MARGIN)
        for j, name in enumerate(header):
            tx, anchor = anchor_x(x, j)
            out.append(
                f'<text x="{tx:.1f}" y="{MARGIN + HEADER_HEIGHT / 2 + 7}" fill="#ffffff" '
                f'font-weight="700" text-anchor="{anchor}">{escape(name)}</text>'
            )
            x += widths[j]

        y = float(MARGIN + HEADER_HEIGHT)
        for i, row in enumerate(rows):
            rh = row_heights[i]
            out.append(
                f'<rect x="{MARGIN}" y="{y:.1f}" width="{table_w:.1f}" height="{rh}" '
                f'fill="{ZEBRA if i % 2 else "#ffffff"}"/>'
            )
            x = float(MARGIN)
            for j, c in enumerate(row):
                if c.fill:
                    out.append(
                        f'<rect x="{x:.1f}" y="{y:.1f}" width="{widths[j]:.1f}" height="{rh}" '
                        f'fill="{c.fill}"/>'
                    )
                n = len(c.lines)
                for k, line in enumerate(c.lines):
                    ty = y + rh / 2 + 7 + (k - (n - 1) / 2) * LINE_HEIGHT
                    tx, anchor = anchor_x(x, j)
                    out.append(
                        f'<text x="{tx:.1f}" y="{ty:.1f}" text-anchor="{anchor}" '
                        f'xml:space="preserve">{"".join(self._tspan(r) for r in line)}</text>'
                    )
                x += widths[j]
            out.append(
                f'<line x1="{MARGIN}" y1="{y + rh:.1f}" x2="{MARGIN + table_w:.1f}" '
                f'y2="{y + rh:.1f}" stroke="{RULE}"/>'
            )
            y += rh
        out.append(
            f'</g><rect x="{MARGIN}" y="{MARGIN}" width="{table_w:.1f}" height="{body_h:.1f}" '
            f'rx="10" fill="none" stroke="{RULE}" stroke-width="1.5"/></g></svg>'
        )
        return "\n".join(out)

    @staticmethod
    def _tspan(run: Run) -> str:
        attrs = ""
        if run.color:
            attrs += f' fill="{run.color}"'
        if run.bold:
            attrs += ' font-weight="700"'
        if run.scale != 1.0:
            attrs += f' font-size="{FONT_SIZE * run.scale:.1f}"'
        return f"<tspan{attrs}>{escape(run.text)}</tspan>"


MODEL_LINES = {
    "Claude Haiku 5.5": ("Claude", "Haiku 5.5"),
    "Claude Sonnet 5.5": ("Claude", "Sonnet 5.5"),
    "Claude Opus 5.5": ("Claude", "Opus 5.5"),
    "GPT-6.1 Terra": ("GPT-6.1", "Terra"),
    "GPT-6 Sol": ("GPT-6", "Sol"),
    "Gemma 4 31B": ("Gemma 4", "31B"),
    "Gemma 4 26B A4B": ("Gemma 4", "26B A4B"),
    "Kimi K2.6": ("Kimi", "K2.6"),
    "Qwen3 32B": ("Qwen3", "32B"),
    "Mistral Large 4": ("Mistral", "Large 4"),
}


def model_assignments(r: TableRenderer, header: list[str], rows: list[list[str]]) -> str:
    body = [
        [plain(strip_emphasis(row[0]), bold=True)]
        + [cell(*([Run(part)] for part in MODEL_LINES.get(c, (c,)))) for c in row[1:]]
        for row in rows
    ]
    return r.render("Model assignments", header, body, "l" + "c" * 6)


def final_supply_centers(r: TableRenderer, header: list[str], rows: list[list[str]]) -> str:
    body = []
    for row in rows:
        out = [plain(strip_emphasis(row[0]), bold=True)]
        for raw in row[1:-1]:
            value = strip_emphasis(raw.replace(TROPHY, ""))
            if TROPHY in raw:
                out.append(
                    cell(
                        [
                            Run(value, bold=True),
                            Run("  WIN", bold=True, scale=0.7, color=GOLD_TEXT),
                        ],
                        fill=GOLD,
                    )
                )
            elif value == "-":
                out.append(dash())
            else:
                out.append(plain(value))
        average = float(row[-1])
        out.append(
            cell([Run(f"{average:.2f}", bold=True)], fill=tint(BLUE, min(average / 8, 1) * 0.45))
        )
        body.append(out)
    return r.render("Final supply centers", header, body, "l" + "c" * 7)


def score_fill(value: float) -> str:
    if value >= 0:
        return tint(GREEN, min(value / 10, 1) * 0.55)
    return tint(RED, min(-value / 8, 1) * 0.55)


def power_adjusted_scores(r: TableRenderer, header: list[str], rows: list[list[str]]) -> str:
    body = []
    for row in rows:
        mean = float(row[1])
        out = [
            plain(strip_emphasis(row[0]), bold=True),
            cell([Run(signed(mean, 2), bold=True)], fill=score_fill(mean)),
            plain(row[2]),
        ]
        for raw in row[3:]:
            if raw == EN_DASH:
                out.append(dash())
                continue
            lines, values = [], []
            for seat in re.finditer(r"([+-][\d.]+) \((\w+)\)", raw):
                value = float(seat.group(1))
                values.append(value)
                lines.append(
                    [
                        Run(signed(value, 1), bold=True),
                        Run(f"  {seat.group(2)}", scale=SMALL, color=MUTED),
                    ]
                )
            out.append(cell(*lines, fill=score_fill(sum(values) / len(values))))
        body.append(out)
    head = ["Model", "Mean", "Cost/seat", *header[3:]]
    return r.render("Power-adjusted score by model", head, body, "l" + "c" * 8)


def order_complexity(r: TableRenderer, header: list[str], rows: list[list[str]]) -> str:
    colors = {2: SLATE, 3: TEAL, 4: TEAL, 5: TEAL}
    body = [
        [model_name_cell(row[0]), plain(row[1], color=MUTED)]
        + [value_with_detail(c, colors[j]) for j, c in enumerate(row[2:], start=2)]
        for row in rows
    ]
    return r.render("Order complexity by model", header, body, "l" + "c" * 5)


def offensive_defensive(r: TableRenderer, header: list[str], rows: list[list[str]]) -> str:
    colors = {2: ORANGE, 3: SLATE}
    body = [
        [model_name_cell(row[0]), plain(row[1], color=MUTED)]
        + [value_with_detail(c, colors[j]) for j, c in enumerate(row[2:], start=2)]
        for row in rows
    ]
    return r.render("Offensive vs. defensive orders", header, body, "l" + "c" * 3)


def move_success(r: TableRenderer, header: list[str], rows: list[list[str]]) -> str:
    body = [
        [model_name_cell(row[0]), *(value_with_detail(c, GREEN) for c in row[1:])] for row in rows
    ]
    return r.render("Move success rate by model", header, body, "l" + "c" * 4)


TABLE_BUILDERS = [
    ("model-assignments", model_assignments),
    ("final-supply-centers", final_supply_centers),
    ("power-adjusted-scores", power_adjusted_scores),
    ("order-complexity", order_complexity),
    ("offensive-vs-defensive", offensive_defensive),
    ("move-success-rate", move_success),
]


Contender = tuple[str, str, str]  # model, tier, platform


def parse_contenders(markdown: str) -> list[tuple[str, list[Contender]]]:
    """Parse the 'The contenders' bullet list into (family, models)."""
    section = markdown.split("### The contenders", 1)[1].split("###", 1)[0]
    groups: list[tuple[str, list[Contender]]] = []
    for line in section.splitlines():
        family = re.match(r"^- \*\*(.+)\*\*\s*$", line)
        if family:
            groups.append((family.group(1), []))
            continue
        model = re.match(r"^\s+- (.+?): ([^,]+), (.+)$", line)
        if model and groups:
            groups[-1][1].append((model.group(1), model.group(2), model.group(3)))
    return groups


TIER_COLORS = {
    "Frontier-High": "#4fb0b8",
    "Frontier-Medium": "#96d0d3",
    "Mid": "#adc3ea",
    "Small": "#f6cb9e",
}
# Vendor prefix in the summary -> (display name, logo file in the icon set).
VENDOR_PREFIXES = {
    "Anthropic ": ("Anthropic", "claude-color"),
    "OpenAI ": ("OpenAI", "openai"),
    "Google ": ("Google", "gemma-color"),
    "Moonshot ": ("Moonshot AI", "kimi-color"),
    "Z.AI ": ("Z.AI", "zai"),
}
# Models listed without a vendor prefix.
BARE_VENDORS = {
    "Mistral Large 4": ("Mistral AI", "mistral-color"),
    "Qwen3 32B": ("Alibaba", "qwen-color"),
}
PLATFORMS = {
    "Amazon Bedrock": ("Bedrock", "bedrock-color"),
    "Amazon Bedrock (Mantle)": ("Bedrock (Mantle)", "bedrock-color"),
    "Ollama Cloud": ("Ollama Cloud", "ollama"),
}


def inline_icon(icons_dir: Path, name: str, x: float, y: float, size: int) -> str:
    svg = (icons_dir / f"{name}.svg").read_text()
    svg = re.sub(r"<title>.*?</title>", "", svg)
    svg = svg.replace("currentColor", INK)
    svg = re.sub(r'\sstyle="[^"]*"', "", svg, count=1)
    svg = svg.replace('height="1em"', f'height="{size}"', 1)
    return svg.replace('width="1em"', f'width="{size}" x="{x:.1f}" y="{y:.1f}"', 1)


def svg_text(
    x: float,
    y: float,
    text: str,
    size: int,
    bold: bool = False,
    fill: str = INK,
    anchor: str = "start",
) -> str:
    weight = ' font-weight="700"' if bold else ""
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}"{weight} fill="{fill}" '
        f'text-anchor="{anchor}">{escape(text)}</text>'
    )


def contender_cards(
    groups: list[tuple[str, list[Contender]]], icons_dir: Path, measurer: TextMeasurer
) -> str:
    gap, header_h, card_h, card_gap = 16, 60, 168, 14
    column_w = (WIDTH - 2 * MARGIN - 3 * gap) / len(groups)
    rows = max(len(models) for _, models in groups)
    height = MARGIN + header_h + 14 + rows * card_h + (rows - 1) * card_gap + MARGIN
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" '
        f'viewBox="0 0 {WIDTH} {height}" role="img"><title>The contenders</title>',
        f'<g font-family="{FONT_FAMILY}" fill="{INK}">',
    ]
    for gi, (family, models) in enumerate(groups):
        x = MARGIN + gi * (column_w + gap)
        out.append(
            f'<rect x="{x:.1f}" y="{MARGIN}" width="{column_w:.1f}" height="{header_h}" rx="12" '
            f'fill="{HEADER_BG}"/>'
            + svg_text(
                x + column_w / 2,
                MARGIN + header_h / 2 + 8,
                family,
                size=23,
                bold=True,
                fill="#ffffff",
                anchor="middle",
            )
        )
        for k, (model, tier, platform) in enumerate(models):
            y = MARGIN + header_h + 14 + k * (card_h + card_gap)
            vendor, logo = BARE_VENDORS.get(model, ("", ""))
            name = model
            for prefix, (vendor_name, logo_name) in VENDOR_PREFIXES.items():
                if model.startswith(prefix):
                    vendor, logo, name = vendor_name, logo_name, model[len(prefix) :]
            platform_name, platform_logo = PLATFORMS[platform]
            chip_w = measurer.width(tier, 16, True) + 24
            out.append(
                f'<rect x="{x:.1f}" y="{y}" width="{column_w:.1f}" height="{card_h}" rx="12" '
                f'fill="{ZEBRA}" stroke="{RULE}" stroke-width="1.5"/>'
                + inline_icon(icons_dir, logo, x + 16, y + 16, 38)
                + svg_text(x + 66, y + 42, vendor, size=17, fill=MUTED)
                + svg_text(x + 16, y + 84, name, size=21, bold=True)
                + f'<rect x="{x + 16:.1f}" y="{y + 98}" width="{chip_w:.1f}" height="28" rx="14" '
                f'fill="{TIER_COLORS[tier]}"/>'
                + svg_text(x + 16 + chip_w / 2, y + 118, tier, size=16, bold=True, anchor="middle")
                + inline_icon(icons_dir, platform_logo, x + 16, y + 134, 22)
                + svg_text(x + 46, y + 151, platform_name, size=16, fill=MUTED)
            )
    out.append("</g></svg>")
    return "\n".join(out)


def generate(summary: Path, output_dir: Path, icons_dir: Path, font_dir: Path) -> list[Path]:
    markdown = summary.read_text()
    measurer = TextMeasurer(font_dir)
    renderer = TableRenderer(measurer)
    tables = parse_tables(markdown)
    if len(tables) != len(TABLE_BUILDERS):
        raise ValueError(f"Expected {len(TABLE_BUILDERS)} tables in {summary}, found {len(tables)}")

    output_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for (name, build), (header, rows) in zip(TABLE_BUILDERS, tables, strict=True):
        path = output_dir / f"{name}.svg"
        path.write_text(build(renderer, header, rows))
        written.append(path)
    if icons_dir.is_dir():
        path = output_dir / "contenders.svg"
        path.write_text(contender_cards(parse_contenders(markdown), icons_dir, measurer))
        written.append(path)
    else:
        print(f"Skipping contenders: icon set not found at {icons_dir} (see module docstring)")
    return written


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--output-dir", type=Path, required=True, help="Directory for the SVG files"
    )
    parser.add_argument(
        "--summary", type=Path, required=True, help="Markdown file holding the tables"
    )
    parser.add_argument("--icons-dir", type=Path, default=DEFAULT_ICONS)
    parser.add_argument("--font-dir", type=Path, default=DEFAULT_FONT_DIR)
    args = parser.parse_args()
    for path in generate(args.summary, args.output_dir, args.icons_dir, args.font_dir):
        print("wrote", path)


if __name__ == "__main__":
    main()
