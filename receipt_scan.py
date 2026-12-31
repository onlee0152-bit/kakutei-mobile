"""撮った写真からレシートの紙だけを見つけて、余白を落として切り出す。

2026-12-30 ONLEE：freee の撮影のように余白は捨ててレシートだけを残したい。
1枚の写真に複数（10枚前後）並べて撮ったら、1枚ずつに分けたい。

まず、この中の画像処理だけで探す。紙は明るくて色が薄いので、机との差で
切り分ける。自信がないときは何も返さない（レシートの一部を切り落とすより、
余白が残るほうを選ぶ）。

画像処理は、レシート同士がくっつく・写真の端にかかる・白い机、で数え落とす
（2026-12-31 ONLEE「まだ1枚ずつしか認識しない」）。そのときのために、AI に
枠を探してもらう関数（locate）を受け取り、AI のほうが多く見つけたら採る。
"""
import io
import logging
import math
import threading
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

logger = logging.getLogger(__name__)

DETECT_MAX_PX = 800       # 紙を探すときの縮小サイズ
PRINT_CHECK_PX = 1600     # 印字があるかを見るときの縮小サイズ
CROP_MAX_PX = 1600        # 切り出した1枚の長い辺（細長いレシートでも文字が読める大きさ）
CROP_QUALITY = 72
PREVIEW_MAX_PX = 1100
MIN_AREA = 0.012          # 写真の面積に対する1枚の最小の割合
MIN_SINGLE_AREA = 0.05    # 1枚だけのときに切り抜いてよい最小の割合
MAX_RATIO = 9.0           # 細長さの上限
MIN_FILL = 0.80           # 長方形にどれだけ詰まっているか
MIN_EDGE_CONTRAST = 20    # 4辺の内と外の明るさ・色の差
CROP_PAD = 0.012          # 切り出すときに足す余白（紙の端を欠かさない）
AI_CROP_PAD = 0.025       # AI の枠は少し大まかなので、余白を多めに足す
# 1枚だけ見つかったとき、長い辺が短い辺のこの倍数より短ければ AI にも確かめる
AI_SINGLE_RATIO = 1.8
OTHER_PAPER_SHARE = 0.3   # 枠の外の紙の色が、枠の面積のこの割合を超えたら AI に確かめる
LOCATE_MAX_PX = 1600      # AI に枠を探してもらうときに送る大きさ
MAX_RECEIPTS = 20
SCAN_MAX_PX = 4032          # 調べる写真の長い辺の上限（12MP まではそのまま、大きい写真は縮める）

# 写真を展開して調べる処理はメモリを大きく使うので、サーバー全体で1枚ずつにする
# （Render Starter は 512MB。2026-12-31 のメモリ超過の対策）。AI の呼び出し中は解放する。
_HEAVY = threading.Lock()


@dataclass
class Box:
    """元の写真の画素で表した、傾いた長方形（角度は度・画面で時計回りが正）。"""

    cx: float
    cy: float
    w: float
    h: float
    angle: float


@dataclass
class Scan:
    crops: list      # 切り出した JPEG（bytes）。上の段から左→右の順
    preview: bytes   # 枠と番号を描いた写真（JPEG）

    @property
    def count(self) -> int:
        return len(self.crops)


def _otsu(channel: np.ndarray) -> int:
    hist = np.bincount(channel.ravel(), minlength=256).astype(float)
    total = hist.sum()
    weight = np.cumsum(hist)
    moment = np.cumsum(hist * np.arange(256))
    rest = total - weight
    with np.errstate(divide="ignore", invalid="ignore"):
        between = weight * rest * (moment / weight - (moment[-1] - moment) / rest) ** 2
    return int(np.argmax(np.nan_to_num(between)))


def _shrink(mask: np.ndarray) -> np.ndarray:
    out = mask.copy()
    out[1:] &= mask[:-1]
    out[:-1] &= mask[1:]
    out[:, 1:] &= mask[:, :-1]
    out[:, :-1] &= mask[:, 1:]
    out[0] = out[-1] = False
    out[:, 0] = out[:, -1] = False
    return out


def _components(mask: np.ndarray) -> list:
    """つながった塊ごとの {行: [左端, 右端]} を返す（行の連なりで結ぶ）。"""
    parent: list = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    runs = []
    previous: list = []
    for y in range(mask.shape[0]):
        row = np.concatenate(([False], mask[y], [False]))
        edges = np.flatnonzero(row[1:] != row[:-1])
        current = []
        start_at = 0
        for left, right in zip(edges[::2].tolist(), (edges[1::2] - 1).tolist()):
            label = len(parent)
            parent.append(label)
            while start_at < len(previous) and previous[start_at][1] < left:
                start_at += 1
            for p_left, p_right, p_label in previous[start_at:]:
                if p_left > right:
                    break
                a, b = find(label), find(p_label)
                if a != b:
                    parent[a] = b
            current.append((left, right, label))
            runs.append((y, left, right, label))
        previous = current
    groups: dict = {}
    for y, left, right, label in runs:
        rows = groups.setdefault(find(label), {})
        span = rows.get(y)
        if span is None:
            rows[y] = [left, right]
        else:
            span[0] = min(span[0], left)
            span[1] = max(span[1], right)
    return list(groups.values())


def _hull(points: list) -> list:
    points = sorted(set(points))
    if len(points) < 3:
        return points

    def half(seq):
        chain: list = []
        for p in seq:
            while len(chain) > 1 and (
                (chain[-1][0] - chain[-2][0]) * (p[1] - chain[-2][1])
                - (chain[-1][1] - chain[-2][1]) * (p[0] - chain[-2][0])
            ) <= 0:
                chain.pop()
            chain.append(p)
        return chain[:-1]

    return half(points) + half(points[::-1])


def _min_rect(hull: list):
    """凸包を囲む最小の長方形。角度は ±45 度の中に寄せ、w は画面の横向きの辺。"""
    pts = np.array(hull, dtype=float)
    best = None
    for i in range(len(hull)):
        ax, ay = hull[i]
        bx, by = hull[(i + 1) % len(hull)]
        angle = math.atan2(by - ay, bx - ax)
        while angle > math.pi / 4:
            angle -= math.pi / 2
        while angle <= -math.pi / 4:
            angle += math.pi / 2
        c, s = math.cos(angle), math.sin(angle)
        u = pts[:, 0] * c + pts[:, 1] * s
        v = -pts[:, 0] * s + pts[:, 1] * c
        w, h = u.max() - u.min(), v.max() - v.min()
        if best is None or w * h < best[0]:
            um, vm = (u.max() + u.min()) / 2, (v.max() + v.min()) / 2
            best = (w * h, um * c - vm * s, um * s + vm * c, w, h, angle)
    return best


def _edge_contrast(rgb: np.ndarray, box: Box) -> float:
    """4辺のうち、内と外の差が一番小さい辺の差。紙の途中で切った枠は小さくなる。"""
    height, width = rgb.shape[:2]
    rad = math.radians(box.angle)
    c, s = math.cos(rad), math.sin(rad)
    steps = np.linspace(-0.4, 0.4, 41)
    worst = 255.0
    for axis, sign in ((0, -1), (0, 1), (1, -1), (1, 1)):
        clearest = 0.0
        # 紙の影などで枠が少し外にずれても拾えるよう、内外の幅を何通りか比べる。
        for gap in (5.0, 11.0, 18.0):
            side = []
            for offset in (-gap, gap):
                if axis == 0:
                    u = np.full_like(steps, sign * (box.w / 2 + offset))
                    v = steps * box.h
                else:
                    u = steps * box.w
                    v = np.full_like(steps, sign * (box.h / 2 + offset))
                x = np.clip(np.rint(box.cx + u * c - v * s).astype(int), 0, width - 1)
                y = np.clip(np.rint(box.cy + u * s + v * c).astype(int), 0, height - 1)
                side.append(np.median(rgb[y, x], axis=0))
            clearest = max(clearest, float(np.linalg.norm(side[0] - side[1]) / math.sqrt(3)))
        worst = min(worst, clearest)
    return worst


def _has_print(gray: Image.Image, box: Box, scale: float) -> bool:
    """枠の中に印字があるか（白いキーや無地の紙を除く）。"""
    original = Box(box.cx * scale, box.cy * scale, box.w * scale * 0.86, box.h * scale * 0.92, box.angle)
    patch = _crop(gray, original, Image.Resampling.NEAREST)
    patch.thumbnail((420, 420), Image.Resampling.BILINEAR)
    values = np.asarray(patch, dtype=np.int16)
    paper = np.percentile(values, 80)
    dark = float((values < paper - 35).mean())
    return 0.012 <= dark <= 0.55


def _boxes_at(channel: np.ndarray, threshold: int, rgb: np.ndarray, gray: Image.Image, scale: float) -> list:
    mask = channel > threshold
    shrink = 2
    for _ in range(shrink):
        mask = _shrink(mask)
    height, width = channel.shape
    area = height * width
    found = []
    for rows in _components(mask):
        filled = sum(right - left + 1 for left, right in rows.values())
        if filled < area * MIN_AREA * 0.7:
            continue
        ys = rows.keys()
        lefts = min(left for left, _ in rows.values())
        rights = max(right for _, right in rows.values())
        # 写真の端にかかる塊は、切れた紙か背景なので使わない。
        if min(ys) <= shrink + 1 or max(ys) >= height - shrink - 2:
            continue
        if lefts <= shrink + 1 or rights >= width - shrink - 2:
            continue
        points = []
        for y, (left, right) in rows.items():
            points += [(left, y), (right + 1, y), (left, y + 1), (right + 1, y + 1)]
        rect = _min_rect(_hull(points))
        _, cx, cy, w, h, angle = rect
        if w < 12 or h < 12:
            continue
        fill = filled / (w * h)
        box = Box(cx, cy, w + 2 * shrink, h + 2 * shrink, math.degrees(angle))
        share = box.w * box.h / area
        ratio = max(box.w, box.h) / min(box.w, box.h)
        if fill < MIN_FILL or share < MIN_AREA or ratio > MAX_RATIO:
            continue
        if _edge_contrast(rgb, box) < MIN_EDGE_CONTRAST:
            continue
        if not _has_print(gray, box, scale):
            continue
        found.append((box, share * min(fill, 1.0) ** 3))
    return found


def _shrunk(image: Image.Image, max_px: int, resample) -> Image.Image:
    """長い辺を max_px までにした画像。大きい写真を丸ごと複製しない。

    もともと小さければ同じ画像を返すので、受け取った側で書き込まないこと。
    """
    if max(image.size) <= max_px:
        return image
    scale = max_px / max(image.size)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, resample, reducing_gap=2.0)


def find_receipts(image: Image.Image) -> list:
    """向き補正済みの RGB 画像から、レシートらしい紙の枠を読む順に返す。"""
    small = _shrunk(image, DETECT_MAX_PX, Image.Resampling.BOX)
    scale = image.width / small.width
    rgb = np.asarray(small, dtype=np.int16)
    medium = _shrunk(image, PRINT_CHECK_PX, Image.Resampling.BOX)
    gray = medium.convert("L")
    gray_scale = medium.width / small.width

    # 1) 紙は「どの色成分も明るい」。 2) だめなら、写真の縁（机）の色との差。
    paper = rgb.min(axis=2).astype(np.uint8)
    ring = max(2, round(min(small.size) * 0.02))
    border = np.concatenate(
        [
            rgb[:ring].reshape(-1, 3),
            rgb[-ring:].reshape(-1, 3),
            rgb[:, :ring].reshape(-1, 3),
            rgb[:, -ring:].reshape(-1, 3),
        ]
    )
    background = np.median(border, axis=0)
    distance = (np.sqrt(((rgb - background) ** 2).sum(axis=2) / 3)).clip(0, 255).astype(np.uint8)

    best: list = []
    best_score = 0.0
    for channel, base in ((paper, int(np.median(border.min(axis=1)))), (distance, 0)):
        otsu = _otsu(channel)
        # 低いしきい値から試す。同じくらいの出来なら、紙を大きく残すほうを残す。
        thresholds = sorted(
            {max(18, base + 22), max(18, base + 40), max(18, int(base + (otsu - base) * 0.6)), max(18, otsu)}
        )
        for threshold in thresholds:
            if threshold >= 250:
                continue
            found = _boxes_at(channel, threshold, rgb, gray, gray_scale)
            score = sum(value for _, value in found)
            if score > best_score * 1.08:
                best, best_score = [box for box, _ in found], score
    return [
        Box(b.cx * scale, b.cy * scale, b.w * scale, b.h * scale, b.angle)
        for b in _reading_order(best)
    ]


def _reading_order(boxes: list) -> list:
    rest = sorted(boxes, key=lambda b: b.cy - b.h / 2)
    ordered: list = []
    while rest:
        first = rest[0]
        top = first.cy - first.h / 2
        row = [b for b in rest if (b.cy - b.h / 2) - top < first.h * 0.5]
        ordered += sorted(row, key=lambda b: b.cx)
        rest = [b for b in rest if b not in row]
    return ordered


def _crop(image: Image.Image, box: Box, resample=Image.Resampling.BICUBIC, clip=False) -> Image.Image:
    """枠の傾きを直して切り出す。"""
    radius = math.ceil(math.hypot(box.w, box.h) / 2) + 2
    left, top = round(box.cx) - radius, round(box.cy) - radius
    region = image.crop((left, top, left + radius * 2, top + radius * 2))
    if abs(box.angle) > 0.3:
        region = region.rotate(box.angle, resample=resample)
    half_w, half_h = box.w / 2, box.h / 2
    if clip:  # AI の枠は傾きが無く写真の外にはみ出すことがある
        return image.crop(
            (
                max(0, round(box.cx - half_w)),
                max(0, round(box.cy - half_h)),
                min(image.width, round(box.cx + half_w)),
                min(image.height, round(box.cy + half_h)),
            )
        )
    return region.crop(
        (
            round(radius - half_w),
            round(radius - half_h),
            round(radius + half_w),
            round(radius + half_h),
        )
    )


def _covers(box: Box, x: float, y: float) -> bool:
    """点が枠の中（少し外まで含む）にあるか。"""
    c, s = math.cos(math.radians(box.angle)), math.sin(math.radians(box.angle))
    dx, dy = x - box.cx, y - box.cy
    return abs(dx * c + dy * s) <= box.w * 0.55 and abs(-dx * s + dy * c) <= box.h * 0.55


def _jpeg(image: Image.Image, max_px: int, quality: int = CROP_QUALITY) -> bytes:
    image = _shrunk(image, max_px, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _preview(image: Image.Image, boxes: list) -> bytes:
    canvas = _shrunk(image, PREVIEW_MAX_PX, Image.Resampling.LANCZOS)
    if canvas is image:
        canvas = image.copy()  # この上に枠を描くので、元の画像は汚さない
    scale = canvas.width / image.width
    draw = ImageDraw.Draw(canvas)
    line = max(3, round(max(canvas.size) / 250))
    radius = max(13, round(max(canvas.size) / 45))
    try:
        font = ImageFont.load_default(size=round(radius * 1.3))
    except TypeError:  # 古い Pillow
        font = ImageFont.load_default()
    for number, box in enumerate(boxes, start=1):
        c, s = math.cos(math.radians(box.angle)), math.sin(math.radians(box.angle))
        corners = [
            (
                (box.cx + u * box.w / 2 * c - v * box.h / 2 * s) * scale,
                (box.cy + u * box.w / 2 * s + v * box.h / 2 * c) * scale,
            )
            for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
        draw.line(corners + corners[:1], fill=(37, 99, 235), width=line, joint="curve")
        x, y = box.cx * scale, box.cy * scale
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(37, 99, 235))
        draw.text((x, y), str(number), fill=(255, 255, 255), font=font, anchor="mm")
    return _jpeg(canvas, PREVIEW_MAX_PX, 80)


def _boxes_from_ai(raw_boxes, width: int, height: int) -> list:
    """AI の [ymin, xmin, ymax, xmax]（0〜1000）を元の写真の枠にする。

    形のおかしい枠、小さすぎる枠、ほぼ同じ場所を指す枠は捨てる。
    """
    found: list = []
    for raw in raw_boxes or []:
        try:
            top, left, bottom, right = [min(1000.0, max(0.0, float(v))) for v in raw]
        except (TypeError, ValueError):
            continue
        x0, x1 = left * width / 1000, right * width / 1000
        y0, y1 = top * height / 1000, bottom * height / 1000
        if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) < width * height * MIN_AREA:
            continue
        box = Box((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, 0.0)
        if any(_overlap(box, other) > 0.6 for other in found):
            continue
        found.append(box)
    return _reading_order(found[:MAX_RECEIPTS])


def _overlap(a: Box, b: Box) -> float:
    """小さいほうの枠のうち、重なっている割合（傾きの無い枠どうし）。"""
    w = min(a.cx + a.w / 2, b.cx + b.w / 2) - max(a.cx - a.w / 2, b.cx - b.w / 2)
    h = min(a.cy + a.h / 2, b.cy + b.h / 2) - max(a.cy - a.h / 2, b.cy - b.h / 2)
    return max(w, 0.0) * max(h, 0.0) / min(a.w * a.h, b.w * b.h)


def _ai_boxes(image: Image.Image, locate) -> list:
    if locate is None:
        return []
    try:
        answer = locate(_jpeg(image, LOCATE_MAX_PX, 80))
        return _boxes_from_ai(answer, image.width, image.height)
    except Exception:
        # 混雑などで AI が使えないときは、画像処理の結果だけで進める。
        logger.warning("receipt locate failed", exc_info=True)
        return []


def _local_boxes(image: Image.Image) -> list:
    """画像処理で見つけた枠のうち、切り抜いてよいもの。"""
    boxes = find_receipts(image)
    if len(boxes) == 1:
        only = boxes[0]
        if only.w * only.h < image.width * image.height * MIN_SINGLE_AREA:
            return []
        # 1枚だけなら、写真の真ん中にある紙だけを切り抜く。端の別の紙を
        # 拾って、真ん中の本命（端まで写ったレシートなど）を捨てないため。
        if not _covers(only, image.width / 2, image.height / 2):
            return []
    return boxes


def _other_paper(image: Image.Image, box: Box) -> bool:
    """枠の外に、枠の中の紙と同じ色の部分がまとまった量だけあるか。

    写真の端にかかった別のレシートは画像処理では枠にしないので、
    残った「紙の色」の量で気づく。机が紙に近い色のときも真になる
    （AI に確かめるだけなので、結果は変わらない）。
    """
    small = _shrunk(image, 400, Image.Resampling.BOX)
    scale = small.width / image.width
    rgb = np.asarray(small, dtype=np.int16)
    ys, xs = np.mgrid[0:small.height, 0:small.width]
    dx, dy = xs + 0.5 - box.cx * scale, ys + 0.5 - box.cy * scale
    cos, sin = math.cos(math.radians(box.angle)), math.sin(math.radians(box.angle))
    u, v = np.abs(dx * cos + dy * sin), np.abs(dy * cos - dx * sin)
    half_w, half_h = box.w * scale / 2, box.h * scale / 2
    inside = (u <= half_w) & (v <= half_h)
    if not inside.any():
        return True
    paper = np.median(rgb[inside], axis=0)
    around = (u > half_w + 4) | (v > half_h + 4)
    alike = (np.abs(rgb - paper).max(axis=2) < 30) & around
    return alike.sum() > inside.sum() * OTHER_PAPER_SHARE


def _needs_ai(image: Image.Image, boxes) -> bool:
    """AI にも枠を探してもらうか。

    AI を呼ぶと読み取りの前に通信が1回増えて遅くなる。細長いレシートが
    ちょうど1枚見つかり、ほかに紙が写っていない普通の写真では呼ばない。
    横に並んだ・接した2枚は正方形に近い1つの枠になるので、そのときは呼ぶ。
    """
    if len(boxes) != 1:
        return True
    long_side, short_side = max(boxes[0].w, boxes[0].h), min(boxes[0].w, boxes[0].h)
    return long_side < short_side * AI_SINGLE_RATIO or _other_paper(image, boxes[0])


def _open_photo(data: bytes, max_px):
    """写真を向き補正済みの RGB で開く。PNG などは None。余分な複製を作らない。"""
    image = Image.open(io.BytesIO(data))
    if (image.format or "").upper() in ("PNG", "PDF", "GIF"):
        return None
    longest = max(image.size)
    if max_px and longest > max_px:
        shrink = max_px / longest
        if longest > SCAN_MAX_PX:
            shrink = min(shrink, 0.5)  # 12MP を超える写真は半分で足りる（24MP → 6MP）
        # JPEG は展開の段階で小さくできる（draft）。
        image.draft("RGB", (int(image.width * shrink), int(image.height * shrink)))
    # exif_transpose は向きが正しくても丸ごと複製するので、必要なときだけ呼ぶ。
    if image.getexif().get(0x0112, 1) != 1:
        image = ImageOps.exif_transpose(image)
    if image.mode != "RGB":
        image = image.convert("RGB")
    image.load()
    if max_px:
        image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    return image


def scan_photo(data: bytes, locate=None, max_px=SCAN_MAX_PX):
    """写真1枚を調べる。切り出せるレシートが無い・開けないときは None。

    1枚だけのときは、写真の中で十分な大きさがあるときだけ切り出す。
    PNG（スクリーンショット）や PDF は切り抜かない。
    locate(jpeg) は AI が見つけた枠の一覧を返す関数（無ければ画像処理だけ）。
    AI の枠は、2枚以上あって画像処理より多いときだけ使う。
    長い辺が max_px より大きい写真は、その大きさにしてから調べる（全部は展開せず、
    サーバーのメモリを抑える）。
    """
    try:
        with _HEAVY:
            image = _open_photo(data, max_px)
            if image is None:
                return None
            boxes = _local_boxes(image)
        pad_ratio = CROP_PAD
        from_ai = _ai_boxes(image, locate) if locate and _needs_ai(image, boxes) else []
        used_ai = len(from_ai) >= 2 and len(from_ai) > len(boxes)
        if used_ai:
            boxes, pad_ratio = from_ai, AI_CROP_PAD
        if not boxes:
            return None
        padded = []
        for b in boxes:
            pad = max(b.w, b.h) * pad_ratio
            padded.append(Box(b.cx, b.cy, b.w + pad * 2, b.h + pad * 2, b.angle))
        with _HEAVY:
            return Scan(
                crops=[_jpeg(_crop(image, b, clip=used_ai), CROP_MAX_PX) for b in padded],
                preview=_preview(image, padded),
            )
    except Exception:
        # 切り抜きは「できたら嬉しい」処理。失敗しても撮影と読み取りは止めない。
        logger.warning("receipt scan failed", exc_info=True)
        return None
