"""Generates docs/architecture/aws-architecture.png in the style of AWS reference architectures.

Icons sit on a fixed grid and arrows are routed by hand (thin black right-angle lines with small
solid arrowheads, labels on the line), which Graphviz cannot do reliably. The layout is 1200
logical px wide (three tiers: web/orchestration, data/agents, models) and saved at 2x, so it is
crisp and the text stays readable when displayed at 1200px. Requires Pillow, cairosvg
and the official AWS Architecture Icons package (https://aws.amazon.com/architecture/icons/); none
is a project dependency. Unzip the icon package somewhere and point AWS_ICON_DIR at it:

    python3 -m venv /tmp/dgvenv && /tmp/dgvenv/bin/pip install pillow cairosvg
    AWS_ICON_DIR=/path/to/unzipped/icons \\
        /tmp/dgvenv/bin/python docs/architecture/diagrams/aws_architecture.py

Keep in sync with cdk/lib/*.ts (one stack per concern: web, api, data, engine, agent,
orchestration).
"""

import io
import os
from dataclasses import dataclass
from pathlib import Path

import cairosvg
from PIL import Image, ImageDraw, ImageFont

ICON_DIR = Path(os.environ.get("AWS_ICON_DIR", "")).expanduser()
OUTPUT = Path(__file__).resolve().parent.parent / "aws-architecture.png"
FONT_DIR = Path("/usr/share/fonts/truetype/liberation")

S = 2  # output scale: 1200 logical px are saved as 2400 px for crisp lines and text
WIDTH = 1200
ICON = 56
LINE = 16  # caption line height
INK = "#16191f"
SUBTEXT = "#4a5360"
GROUP_BORDER = "#7d8998"
GROUP_FILL = "#f7f8f9"
CLOUD_BORDER = "#232f3e"
ROW = 140
PAD_X, PAD_TOP, PAD_BOTTOM = 26, 36, 18


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / f"LiberationSans-{name}.ttf"), size * S)


F_NAME, F_SUB, F_LABEL, F_GROUP, F_TITLE = (
    font("Bold", 13),
    font("Regular", 12),
    font("Regular", 12),
    font("Bold", 14),
    font("Bold", 22),
)
_measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))


def text_width(value: str, fnt: ImageFont.FreeTypeFont) -> float:
    return float(_measure.textlength(value, font=fnt)) / S


def load_icon(pattern: str, size: int) -> Image.Image:
    """Official service icon (Arch_*_64@5x.png), or a general/group icon rasterised from its SVG."""
    matches = sorted(ICON_DIR.glob(f"**/{pattern}"))
    if not matches:
        raise SystemExit(f"{pattern} not found; set AWS_ICON_DIR to the unzipped AWS icon package")
    if matches[0].suffix == ".svg":
        png = cairosvg.svg2png(url=str(matches[0]), output_width=size * S, output_height=size * S)
        return Image.open(io.BytesIO(png)).convert("RGBA")
    return (
        Image.open(matches[0])
        .convert("RGBA")
        .resize((size * S, size * S), Image.Resampling.LANCZOS)
    )


def service(name: str) -> str:
    return f"Arch_{name}_64@5x.png"


@dataclass
class Node:
    name: str
    sub: str
    icon: str
    x: float  # icon centre in diagram px
    y: float

    @property
    def width(self) -> float:
        return max(ICON, text_width(self.name, F_NAME), text_width(self.sub, F_SUB))

    @property
    def bottom(self) -> float:  # below the caption
        return self.y + ICON / 2 + 8 + LINE + (LINE if self.sub else 0)

    def port(self, side: str) -> tuple[float, float]:
        half = ICON / 2
        return {
            "e": (self.x + half, self.y),
            "w": (self.x - half, self.y),
            "n": (self.x, self.y - half),
            "s": (self.x, self.bottom),
        }[side]


# Column and row centres (diagram px). Tier 1: users, web/API, orchestration; tier 2: data and
# agents; tier 3: models (and the external providers below the cloud box).
X = {
    "users": 64,
    "web1": 280,
    "web2": 440,
    "orch1": 700,
    "orch2": 920,
    "ssm": 320,
    "tables": 520,
    "secrets": 715,
    "runtimes": 885,
    "memory": 1070,
}
Y = [150, 150 + ROW, 150 + ROW * 2, 660, 850]
EXTERNAL_Y = 1010

users = Node("Users", "(creators, viewers)", "Res_Users_48_Light.svg", X["users"], Y[1])
cdn = Node("CDN", "(Amazon CloudFront)", service("Amazon-CloudFront"), X["web1"], Y[0])
site = Node("SPA bucket", "(Amazon S3)", service("Amazon-Simple-Storage-Service"), X["web2"], Y[0])
cognito = Node("User pool", "(Amazon Cognito)", service("Amazon-Cognito"), X["web1"], Y[1])
api = Node("REST API", "(Amazon API Gateway)", service("Amazon-API-Gateway"), X["web1"], Y[2])
api_fn = Node("API functions", "(AWS Lambda)", service("AWS-Lambda"), X["web2"], Y[2])
sfn = Node("Game workflow", "(AWS Step Functions)", service("AWS-Step-Functions"), X["orch1"], Y[1])
engine = Node("Engine function", "(AWS Lambda, pydip)", service("AWS-Lambda"), X["orch2"], Y[0])
turn = Node("Turn functions", "(AWS Lambda)", service("AWS-Lambda"), X["orch2"], Y[1])
support = Node("Support functions", "(AWS Lambda)", service("AWS-Lambda"), X["orch2"], Y[2])
tables = Node("Games + Frames", "(Amazon DynamoDB)", service("Amazon-DynamoDB"), X["tables"], Y[3])
ssm = Node(
    "Default config", "(AWS Systems Manager)", service("AWS-Systems-Manager"), X["ssm"], Y[3]
)
secrets = Node(
    "Provider keys", "(AWS Secrets Manager)", service("AWS-Secrets-Manager"), X["secrets"], Y[3]
)
runtimes = Node(
    "Agent runtimes",
    "(Amazon Bedrock AgentCore)",
    service("Amazon-Bedrock-AgentCore"),
    X["runtimes"],
    Y[3],
)
memory = Node(
    "Per-power memory",
    "(Amazon Bedrock AgentCore)",
    service("Amazon-Bedrock-AgentCore"),
    X["memory"],
    Y[3],
)
bedrock = Node(
    "Foundation models", "(Amazon Bedrock)", service("Amazon-Bedrock"), X["runtimes"], Y[4]
)
external = Node(
    "External providers", "(optional)", "Res_Servers_48_Light.svg", X["memory"], EXTERNAL_Y
)

NODES = [
    users,
    cdn,
    site,
    cognito,
    api,
    api_fn,
    sfn,
    engine,
    turn,
    support,
    tables,
    ssm,
    secrets,
    runtimes,
    memory,
    bedrock,
    external,
]
GROUPS = [
    ("Web and API", [cdn, site, cognito, api, api_fn]),
    ("Orchestration", [sfn, engine, turn, support]),
    ("Data", [tables, ssm]),
    ("Agents", [secrets, runtimes, memory]),
    ("Models", [bedrock]),
]


def bounds(nodes: list[Node]) -> tuple[float, float, float, float]:
    return (
        min(n.x - n.width / 2 for n in nodes) - PAD_X,
        min(n.y for n in nodes) - ICON / 2 - PAD_TOP,
        max(n.x + n.width / 2 for n in nodes) + PAD_X,
        max(n.bottom for n in nodes) + PAD_BOTTOM,
    )


@dataclass
class Edge:
    points: list[tuple[float, float]]
    label: str = ""
    seg: int = -1  # index of the end point of the segment the label sits on
    at: float = 0.5  # fraction along that segment
    dashed: bool = False


def route(
    start: Node,
    s_side: str,
    end: Node,
    e_side: str,
    via: float | None = None,
    label: str = "",
    seg: int = -1,
    at: float = 0.5,
    dashed: bool = False,
) -> Edge:
    """Right-angle path bending once at x=via (horizontal exits) or y=via (vertical exits)."""
    (x1, y1), (x2, y2) = start.port(s_side), end.port(e_side)
    if s_side in "ew":
        mid = via if via is not None else (x1 + x2) / 2
        pts = [(x1, y1), (mid, y1), (mid, y2), (x2, y2)]
    else:
        mid = via if via is not None else (y1 + y2) / 2
        pts = [(x1, y1), (x1, mid), (x2, mid), (x2, y2)]
    out = [pts[0]]
    for i in range(1, len(pts) - 1):  # drop corner points on straight runs
        a, b, c = out[-1], pts[i], pts[i + 1]
        if not (a[0] == b[0] == c[0] or a[1] == b[1] == c[1]):
            out.append(b)
    out.append(pts[-1])
    return Edge(out, label, seg, at, dashed)


TIER_GAP = 545  # y of the horizontal runs between tier 1 and tier 2
TURN_GAP = 570
EDGES = [
    route(users, "e", cdn, "w", via=150, label="HTTPS", at=0.5),
    route(users, "e", cognito, "w", via=150, label="Sign in", at=0.5),
    route(users, "e", api, "w", via=150, label="REST + JWT", at=0.5),
    route(cdn, "e", site, "w"),
    route(cognito, "s", api, "n", label="JWT authorizer", dashed=True),
    route(api, "e", api_fn, "w"),
    route(api_fn, "e", sfn, "w", via=560, label="Start / stop"),
    route(api_fn, "s", tables, "n", via=TIER_GAP, label="Read / write", seg=2),
    route(api_fn, "s", ssm, "n", via=TIER_GAP, dashed=True),
    route(sfn, "e", engine, "w", via=805, label="Adjudicate"),
    route(sfn, "e", turn, "w", via=805),
    route(sfn, "e", support, "w", via=805),
    route(support, "s", tables, "n", via=TIER_GAP, label="Frames, spend", seg=2),
    Edge(
        [
            turn.port("e"),
            (1030, turn.y),
            (1030, TURN_GAP),
            (runtimes.x, TURN_GAP),
            runtimes.port("n"),
        ],
        "InvokeAgentRuntime",
        seg=2,
    ),
    route(secrets, "e", runtimes, "w", label="API keys", dashed=True),
    route(runtimes, "e", memory, "w", label="Memory"),
    route(runtimes, "s", bedrock, "n"),
    route(runtimes, "s", external, "n", via=765, dashed=True),
]


def draw_edge(d: ImageDraw.ImageDraw, edge: Edge) -> None:
    pts = [(x * S, y * S) for x, y in edge.points]
    width = int(1.4 * S)
    for (x1, y1), (x2, y2) in zip(pts, pts[1:], strict=False):
        length = abs(x2 - x1) + abs(y2 - y1)
        dx, dy = (x2 - x1) / length, (y2 - y1) / length
        step = (6 + 4) * S if edge.dashed else length
        pos = 0.0
        while pos < length:
            end = min(pos + (6 * S if edge.dashed else length), length)
            d.line(
                [(x1 + dx * pos, y1 + dy * pos), (x1 + dx * end, y1 + dy * end)],
                fill=INK,
                width=width,
            )
            pos += step
    (x1, y1), (x2, y2) = pts[-2], pts[-1]
    length = abs(x2 - x1) + abs(y2 - y1)
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    head, wing = 9 * S, 3.6 * S
    d.polygon(
        [
            (x2, y2),
            (x2 - ux * head - uy * wing, y2 - uy * head + ux * wing),
            (x2 - ux * head + uy * wing, y2 - uy * head - ux * wing),
        ],
        fill=INK,
    )


def draw_label(d: ImageDraw.ImageDraw, edge: Edge) -> None:
    (sx, sy), (ex, ey) = edge.points[edge.seg - 1], edge.points[edge.seg]
    cx, cy = sx + (ex - sx) * edge.at, sy + (ey - sy) * edge.at
    half_w = text_width(edge.label, F_LABEL) / 2 + 4
    d.rectangle([(cx - half_w) * S, (cy - 9) * S, (cx + half_w) * S, (cy + 9) * S], fill="white")
    d.text((cx * S, cy * S), edge.label, font=F_LABEL, fill=INK, anchor="mm")


def build(output: Path) -> None:
    in_cloud = [n for n in NODES if n not in (users, external)]
    left, top, right, bottom = bounds(in_cloud)
    cloud = (left - 10, top - 40, right + 10, bottom + 14)
    width, height = WIDTH, int(external.bottom + 24)
    img = Image.new("RGB", (width * S, height * S), "white")
    d = ImageDraw.Draw(img)

    def box(rect: tuple[float, ...], outline: str, fill: str | None = None) -> None:
        d.rectangle([v * S for v in rect], outline=outline, fill=fill, width=S)

    d.text(
        (width / 2 * S, 14 * S),
        "AI Diplomacy: AWS architecture",
        font=F_TITLE,
        fill=INK,
        anchor="mt",
    )

    box(cloud, CLOUD_BORDER)
    cloud_icon = load_icon("AWS-Cloud_32.svg", 28)
    img.paste(cloud_icon, (int((cloud[0] + 1) * S), int((cloud[1] + 1) * S)), cloud_icon)
    d.text(
        ((cloud[0] + 36) * S, (cloud[1] + 8) * S),
        "AWS Cloud (eu-central-1)",
        font=F_GROUP,
        fill=INK,
        anchor="lt",
    )

    for title, members in GROUPS:
        rect = bounds(members)
        box(rect, GROUP_BORDER, GROUP_FILL)
        d.text(((rect[0] + 10) * S, (rect[1] + 9) * S), title, font=F_GROUP, fill=INK, anchor="lt")

    for node in NODES:
        icon = load_icon(node.icon, ICON)
        img.paste(icon, (int((node.x - ICON / 2) * S), int((node.y - ICON / 2) * S)), icon)
        base = node.y + ICON / 2 + 8
        d.text((node.x * S, base * S), node.name, font=F_NAME, fill=INK, anchor="mt")
        if node.sub:
            d.text((node.x * S, (base + LINE) * S), node.sub, font=F_SUB, fill=SUBTEXT, anchor="mt")

    for edge in EDGES:
        draw_edge(d, edge)
    for edge in EDGES:
        if edge.label:
            draw_label(d, edge)

    # Legend in the free corner of the cloud box.
    lx, ly = cloud[0] + 24, cloud[3] - 70
    for i, (dashed, text) in enumerate(
        [(False, "Request / data flow"), (True, "Authorisation, config, credentials")]
    ):
        y = ly + i * 26
        draw_edge(d, Edge([(lx, y), (lx + 44, y)], dashed=dashed))
        d.text(((lx + 56) * S, y * S), text, font=F_LABEL, fill=INK, anchor="lm")
    img.save(output, optimize=True)


if __name__ == "__main__":
    build(OUTPUT)
