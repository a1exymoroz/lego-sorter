"""Детали на фото: отделить от фона, снять «отпечаток» формы, определить цвет. Всё считается на этом компьютере."""
import os
import threading
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

MODELS = Path(os.environ.get("LEGO_MODELS", r"D:\a1exymoroz\Ai models"))
CUTOUT = MODELS / "rembg" / "isnet-general-use.onnx"  # отделяет предметы от фона
SHAPE = MODELS / "dinov2-small" / "model.onnx"  # превращает картинку в вектор для сравнения
SMALLEST = 0.0003  # доля кадра: пятна меньше этого деталью не считаем
STUDIED = 0.6  # после доучивания отрывы между вариантами шире, этот множитель возвращает их к прежней мерке
FAR = 40  # разница цвета (Lab), после которой ответ не годится для поправки на свет
TURNS = 8  # эталон храним в 8 поворотах: на столе деталь лежит как попало

_sessions, _lock = {}, threading.Lock()


def _run(path, x):
    with _lock:
        if path not in _sessions:
            _sessions[path] = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    s = _sessions[path]
    return s.run(None, {s.get_inputs()[0].name: x.astype(np.float32)})[0]


def _square(img, mask, size=224):
    """Деталь на белом квадрате в одинаковых серых тонах: соседи, свет и цвет не мешают сравнивать форму."""
    ys, xs = np.where(mask if mask.any() else ~mask)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    gray = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    gray[~mask[y0:y1, x0:x1]] = 255
    h, w = gray.shape
    side = int(max(h, w) * 1.1) + 1
    out = np.full((side, side), 255, np.uint8)
    out[(side - h) // 2 : (side - h) // 2 + h, (side - w) // 2 : (side - w) // 2 + w] = gray
    out = cv2.resize(out, (size, size), interpolation=cv2.INTER_AREA)
    body = out < 250
    if body.sum() > 50:
        dark, light = np.percentile(out[body], (3, 97))
        out[body] = np.clip((out[body] - dark) / max(light - dark, 25) * 190 + 30, 0, 245)
    return out


def fingerprints(squares):
    x = np.stack(squares).astype(np.float32)[:, None] / 255
    x = (x - np.array([0.485, 0.456, 0.406]).reshape(1, 3, 1, 1)) / np.array([0.229, 0.224, 0.225]).reshape(1, 3, 1, 1)
    h = _run(SHAPE, x)
    v = np.concatenate([h[:, 0], h[:, 1:].mean(1)], 1)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def turned(square):
    """Отпечатки одной картинки в TURNS поворотах."""
    n, out = square.shape[0], []
    for i in range(TURNS):
        m = cv2.getRotationMatrix2D((n / 2, n / 2), 360 / TURNS * i, 1)
        m[:, 2] += n / 4
        t = cv2.warpAffine(square, m, (n * 3 // 2, n * 3 // 2), borderValue=255)
        out.append(_square(cv2.cvtColor(t, cv2.COLOR_GRAY2BGR), t < 250))
    return fingerprints(out)


def reference(jpeg):
    """Картинка детали из каталога → отпечатки и цвет, каким он выходит на картинках."""
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    mask = img.min(2) < 243
    if not mask.any():
        mask[:] = True
    return turned(_square(img, mask, 320)), _color(img, mask)


def study(rows, owner, lessons):
    """Доучивание на ответах человека: чем одни и те же детали отличаются на наших фото и на картинках каталога.
    lessons: (номер детали, её отпечатки на фото, цвет на фото, цвет в каталоге). Возвращает эталоны и функцию для новых
    фото, в которых это отличие погашено, поэтому лучше узнаются и детали, про которые не спрашивали."""
    unit = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
    photos = np.concatenate([v for _, v, _, _ in lessons])
    twins = np.concatenate([(one := rows[owner == i])[np.argmax(v @ one.T, 1)] for i, v, _, _ in lessons])  # те же повороты в каталоге
    middle, ours, theirs = rows.mean(0), photos.mean(0), twins.mean(0)
    kept = ((photos - ours) * (twins - theirs)).sum() / ((twins - theirs) ** 2).sum()  # какая доля облика детали доходит до фото
    here = ours - kept * (theirs - middle)
    gap = photos - ours - kept * (twins - theirs)
    noise = gap.T @ gap / len(gap)
    size, axes = np.linalg.eigh(noise + np.eye(len(noise), dtype=np.float32) * np.trace(noise) / len(noise))
    calm = (axes / np.sqrt(size)) @ axes.T
    catalog, mine = unit((rows - middle) @ calm), unit((photos - here) @ calm)
    scale = STUDIED * (rows @ photos[::TURNS].T).std() / (catalog @ mine[::TURNS].T).std()
    shot, true = (np.float32([x[k] for x in lessons]) for k in (2, 3))
    plain = np.linalg.norm(shot - true, axis=1) < FAR  # у прозрачных и пёстрых деталей цвет далёк от своего названия
    shot, true = shot[plain], true[plain]
    wide = lambda c: np.c_[c / 50, np.ones(len(c))]
    fix = np.linalg.solve(wide(shot).T @ wide(shot) + 3 * np.eye(4), wide(shot).T @ (true - shot))
    return catalog * scale, mine * scale, lambda prints, labs: (unit((prints - here) @ calm), labs + wide(labs) @ fix)


def lab(bgr):
    return cv2.cvtColor(np.asarray(bgr, np.float32).reshape(1, -1, 3) / 255, cv2.COLOR_BGR2LAB)[0]


def _balance(img, foreign):
    """Поправка на свет: бумагу вокруг детали считаем белой."""
    paper = np.median(img[~foreign], 0) if (~foreign).any() else np.full(3, 240.0)
    p = lab(paper)[0]
    if p[0] < 45 or np.hypot(p[1], p[2]) > 25:  # деталь лежит не на бумаге
        return img
    return np.clip(img * (240 / paper), 0, 255).astype(np.uint8)


def _color(img, mask):
    """Цвет детали в Lab."""
    core = cv2.erode(mask.astype(np.uint8), np.ones((5, 5))).astype(bool)
    px = lab(img[core if core.sum() > 50 else mask])
    lo, hi = np.percentile(px[:, 0], (30, 85))  # без глубоких теней и бликов
    return np.median(px[(px[:, 0] >= lo) & (px[:, 0] <= hi)], 0)


def _sheet(tones):
    """Лист бумаги или светлый стол: самое большое гладкое бесцветное место. → контур листа и цвет бумаги в каждой точке."""
    h, w = tones.shape[:2]
    soft = cv2.GaussianBlur(tones, (0, 0), 1.5)
    flat = (_slope(soft[..., :1]) < 1.2) & (np.hypot(soft[..., 1], soft[..., 2]) < 20) & (soft[..., 0] > 40)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(np.uint8(flat), cv2.MORPH_OPEN, np.ones((5, 5))))
    best = max(range(1, n), key=lambda i: stats[i][4], default=0)
    if not best or stats[best][4] < h * w / 4:
        return None
    paper = labels == best
    hull = cv2.fillConvexPoly(np.zeros((h, w), np.uint8), cv2.convexHull(cv2.findNonZero(np.uint8(paper))), 1)
    # Свет на листе меняется плавно, поэтому цвет бумаги под деталью восстанавливаем многочленом. Тени в подгонку не берём.
    y, x = np.mgrid[0:h, 0:w].astype(np.float32) / max(h, w) - 0.5
    terms = np.stack([x**i * y**j for i in range(4) for j in range(4 - i)], -1)
    use = paper
    for _ in range(4):
        fit = terms @ np.linalg.lstsq(terms[use][::7], tones[use][::7], rcond=None)[0]
        use = paper & (tones[..., 0] - fit[..., 0] > -2.5)
    return cv2.erode(hull, np.ones((13, 13)), borderValue=1) > 0, fit


def _slope(tones):
    """Насколько круто меняется цвет в каждой точке: у края детали резко, у мягкой тени плавно."""
    dx, dy = (cv2.Sobel(tones, cv2.CV_32F, i, 1 - i, scale=1 / 8).reshape(*tones.shape) for i in (1, 0))
    return np.sqrt((dx**2 + dy**2).sum(2))


LEVELS = (0.6, 0.8, 1.0, 1.25, 1.5, 1.8, 2.2, 2.7, 3.3, 4.0, 5.0)
_round = lambda n: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n))


def _relief(diff, inside):
    """По отличию от бумаги: само отличие, крутизна, докуда дошла вода и пятна, где что-то лежит."""
    h, w = inside.shape
    slope = _slope(cv2.GaussianBlur(diff, (0, 0), 1) * np.float32([1, 1.5, 1.5]))
    # Наливаем воду со стороны бумаги. Через размытый край тени она проходит сразу, а в деталь попадает позже всего.
    level = np.full((h, w), len(LEVELS), np.uint8)
    for i in reversed(range(len(LEVELS))):
        wall = cv2.morphologyEx(np.uint8(slope > LEVELS[i]), cv2.MORPH_CLOSE, _round(3))
        n, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8((wall == 0) & inside), connectivity=4)
        if n > 1:
            level[labels == 1 + np.argmax(stats[1:, 4])] = i
    soft = cv2.GaussianBlur(diff, (0, 0), 1)
    spots = np.uint8(((np.hypot(soft[..., 1], soft[..., 2]) > 8) | (np.abs(soft[..., 0]) > 6)) & inside)
    return diff, slope, level, cv2.morphologyEx(spots, cv2.MORPH_OPEN, _round(3))


def _closer(img, mask, inside, paper):
    """Мелкую деталь вырезаем ещё раз с увеличением: в уменьшенном фото её край сливается с тенью."""
    k = max(inside.shape) / max(mask.shape)
    x, y, w, h = cv2.boundingRect(np.uint8(mask))
    if max(w, h) * k > 100:
        return mask
    pad = max(w, h) // 3 + 20
    x0, y0 = max(x - pad, 0), max(y - pad, 0)
    near = np.s_[y0 : y + h + pad, x0 : x + w + pad]
    zoom = min(1, 200 / max(w, h))
    view = cv2.resize(img[near], None, fx=zoom, fy=zoom, interpolation=cv2.INTER_AREA)
    size = view.shape[1::-1]
    old = cv2.resize(np.uint8(mask[near]), size, interpolation=cv2.INTER_NEAREST)
    gx, gy = np.meshgrid((np.arange(size[0]) / zoom + x0) * k, (np.arange(size[1]) / zoom + y0) * k)
    grid = np.float32(gx), np.float32(gy)
    sheet = cv2.remap(np.uint8(inside), *grid, cv2.INTER_NEAREST) > 0
    base = cv2.remap(np.float32(paper), *grid, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    diff, slope, level, spots = _relief(lab(view).reshape(base.shape) - base, sheet)
    n, labels = cv2.connectedComponents(spots)
    shares = np.bincount(labels[old > 0], minlength=n)
    shares[0] = 0
    if not shares.any():
        return mask
    line = cv2.findContours(np.uint8(labels == shares.argmax()), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    one = _part(diff, slope, level, cv2.drawContours(np.zeros_like(spots), line, -1, 1, -1) > 0)
    # Тень и соседи за старым контуром не нужны, дырка остаётся дыркой, если сквозь неё видна бумага.
    hull = cv2.fillConvexPoly(np.zeros_like(old), cv2.convexHull(cv2.findNonZero(old)), 1)
    one &= cv2.dilate(hull, _round(5)) > 0
    one &= (old > 0) | (np.abs(diff).max(2) > 4) | (slope > 1.2)
    whole = max(_islands(one, 1), key=np.sum, default=one)
    lost = (old > 0) & ~whole
    pale = (diff[..., 0][lost] > -5).sum()  # тень темнее бумаги, а это отрезан бок белой детали
    if whole.sum() < 0.4 * old.sum() or pale > 0.15 * old.sum():
        return mask
    one = whole
    out = np.zeros_like(mask)
    out[near] = cv2.resize(np.uint8(one), mask[near].shape[::-1], interpolation=cv2.INTER_NEAREST) > 0
    return out


def _net_on(img, inside):
    """Что видит сеть на листе. Стол закрашиваем и обрезаем, иначе она может принять за предмет весь лист."""
    seen = cv2.resize(np.uint8(inside), img.shape[1::-1], interpolation=cv2.INTER_NEAREST) > 0
    x, y, w, h = cv2.boundingRect(np.uint8(seen))
    near = np.s_[y : y + h, x : x + w]
    crop = img[near].copy()
    crop[~seen[near]] = np.median(img[seen], 0)
    net = np.zeros(img.shape[:2], np.uint8)
    net[near] = _cutout(crop)
    net = cv2.resize(net, inside.shape[::-1], interpolation=cv2.INTER_NEAREST)
    for spot in _islands(net, inside.sum() / 2):  # всё-таки весь лист: такой ответ не помощь
        net[spot] = 0
    return net


def _on_sheet(img):
    """Детали на листе → маски в размере фото или None, если листа не видно."""
    k = 1000 / max(img.shape[:2])
    small = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    h, w = small.shape[:2]
    tones = lab(small).reshape(h, w, 3)
    sheet = _sheet(tones)
    if not sheet:
        return None
    inside, paper = sheet
    diff, slope, level, spots = _relief(tones - paper, inside)
    spots = cv2.morphologyEx(spots, cv2.MORPH_CLOSE, _round(5))
    net = _net_on(img, inside)
    found, least = [], h * w * SMALLEST
    for line in cv2.findContours(spots, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        x, y, a, b = cv2.boundingRect(line)
        near = np.s_[max(y - 12, 0) : y + b + 12, max(x - 12, 0) : x + a + 12]
        spot = cv2.drawContours(np.zeros((h, w), np.uint8), [line], -1, 1, -1)[near] > 0
        if spot.sum() < least or (slope[near][spot] > 2).sum() < spot.sum() ** 0.5:  # одна тень, без резкого края
            continue
        one = _part(diff[near], slope[near], level[near], spot)
        # Сквозь кольцо или раму видна бумага: это дырка. Белую деталь на белом листе от дырки отличает сеть.
        same = (np.abs(diff[near]).max(2) < 4) & (slope[near] < 1.2) & (net[near] == 0)
        one &= cv2.morphologyEx(np.uint8(same), cv2.MORPH_OPEN, _round(7)) == 0
        # Тени соседей сливаются в одно пятно, поэтому каждый отдельный контур — отдельная деталь.
        for piece in _islands(one, least):
            found.append(np.zeros((h, w), bool))
            found[-1][near] = piece
    found = _agree(found, _islands(net & inside, least), least)
    found = [cv2.resize(np.uint8(one), (img.shape[1], img.shape[0]), interpolation=cv2.INTER_NEAREST) > 0 for one in found]
    return [_closer(img, one, inside, paper) for one in found]


def _agree(ours, theirs, least):
    """Сводит наши детали с деталями сети. Мы теряем бледные бока белых деталей и путаем с деталью резкую тень от лампы,
    а сеть не замечает неярких деталей и склеивает соседей."""
    out, common = [], [[int((a & b).sum()) for b in theirs] for a in ours]
    for a, row in zip(ours, common):
        for i, b in enumerate(theirs):
            if row[i] > 0.55 * a.sum():
                alone = sum(r[i] for r in common) < 1.1 * row[i]
                a = b if alone and row[i] > 0.5 * b.sum() else a & (cv2.dilate(np.uint8(b), _round(3)) > 0)
        out += _islands(a, least)
    taken = np.any(out, 0) if out else np.zeros_like(theirs[0]) if theirs else None
    return out + [b for b in theirs if taken[b].mean() < 0.2]


def _islands(mask, least):
    """Отдельные пятна маски, в которых не меньше least точек."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(mask))
    return [labels == i for i in range(1, n) if stats[i][4] >= least]


def _part(diff, slope, level, spot):
    """Пятно — это деталь вместе с тенью. Возвращает маску самой детали."""
    tint = np.hypot(diff[..., 1], diff[..., 2])
    calm = spot & (slope < 0.7 * np.float32((0, *LEVELS))[level])  # ровное место, куда вода дошла поздно: середина детали
    reach = np.cumsum(np.bincount(level[calm], minlength=len(LEVELS) + 1)[::-1])[::-1]
    top = max((i for i in range(1, len(reach)) if reach[i] > 0.12 * spot.sum()), default=1)
    guess = np.full(spot.shape, cv2.GC_PR_BGD, np.uint8)
    guess[spot & ((level >= 4) | (tint > 9))] = cv2.GC_PR_FGD
    guess[((level <= min(1, top - 1)) & (tint < 7)) | (cv2.dilate(np.uint8(spot), _round(5)) == 0)] = cv2.GC_BGD
    guess[calm & (level >= top)] = cv2.GC_FGD
    middle = np.isin(guess, (cv2.GC_FGD, cv2.GC_PR_FGD))
    if middle.all() or not middle.any():  # только деталь или только фон: границу искать не между чем
        return spot
    view = np.uint8(np.clip(diff * (2.2, 4, 4) + 128, 0, 255))
    cv2.setRNGSeed(1)
    cv2.grabCut(view, guess, None, np.zeros((1, 65)), np.zeros((1, 65)), 3, cv2.GC_INIT_WITH_MASK)
    one = cv2.morphologyEx(np.uint8(np.isin(guess, (cv2.GC_FGD, cv2.GC_PR_FGD))), cv2.MORPH_OPEN, _round(5))
    lines = cv2.findContours(one, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not lines:
        return spot
    return cv2.drawContours(np.zeros_like(one), lines, -1, 1, -1) > 0


def _cutout(img):
    x = cv2.resize(img, (1024, 1024), interpolation=cv2.INTER_AREA)[:, :, ::-1].astype(np.float32)
    x = x / max(x.max(), 1) - np.array([0.485, 0.456, 0.406])
    m = _run(CUTOUT, x.transpose(2, 0, 1)[None])[0, 0]
    m = cv2.resize((m - m.min()) / (np.ptp(m) + 1e-6), (img.shape[1], img.shape[0]))
    return (m > 0.5).astype(np.uint8)


def same_scale(score, lengths, sizes):
    """Все детали сняты с одного расстояния, значит пластина 4×4 не может быть длиной с кирпичик 2×8.
    score — похожесть деталей фото (строки) на варианты (столбцы), lengths — длины на фото в пикселях,
    sizes — от и до скольких пупырышков может казаться вариант (nan, если неизвестно).
    Ищем масштаб, при котором лучшие варианты сходятся с фото, и опускаем те, что не сходятся."""
    low, high = np.log(sizes).T
    best = -np.inf
    for scale in np.arange(2, 6, 0.05):  # логарифм числа пикселей в пупырышке
        length = np.log(lengths)[:, None] - scale
        gap = np.nan_to_num(np.maximum(0, np.maximum(length - high, low - length)))
        fit = score - 0.15 * np.minimum(gap, 0.6)
        if fit.max(1).sum() > best:
            best, out = fit.max(1).sum(), fit
    return out


def find_parts(img):
    """Фото (BGR) → список {box, length, square, lab} сверху вниз, слева направо."""
    masks = _on_sheet(img)
    if masks is None:  # детали лежат прямо на столе: верим сети
        net = _cutout(img)
        masks = _islands(cv2.morphologyEx(net, cv2.MORPH_CLOSE, np.ones((7, 7))), net.size * SMALLEST)
    if not masks:
        return []
    foreign = cv2.dilate(np.uint8(np.any(masks, 0)), np.ones((9, 9))) > 0
    parts, found = [], []
    for mask in sorted(masks, key=np.sum, reverse=True):
        # Светлую деталь на бумаге видно кусками: кусок внутри контура большего относится к нему.
        dots = cv2.findNonZero(np.uint8(mask)).reshape(-1, 2)
        center = dots.mean(0).tolist()
        host = next((p for p in parts if cv2.pointPolygonTest(p[1], center, False) >= 0), None)
        if host:
            host[0] |= mask
        else:
            parts.append([mask, cv2.convexHull(dots)])
    for mask, _ in parts:
        left, top, w, h = (int(v) for v in cv2.boundingRect(np.uint8(mask)))
        pad = max(12, max(w, h) // 4)
        near = np.s_[max(top - pad, 0) : top + h + pad, max(left - pad, 0) : left + w + pad]
        crop = _balance(img[near], foreign[near])
        length = max(cv2.minAreaRect(cv2.findNonZero(np.uint8(mask)))[1])
        found.append({"box": [left, top, w, h], "length": length, "square": _square(crop, mask[near]), "lab": _color(crop, mask[near])})
    row = max(1, np.median([f["box"][3] for f in found]))
    return sorted(found, key=lambda f: ((f["box"][1] + f["box"][3] / 2) // row, f["box"][0]))


def cut_out(jpeg, side=600):
    """Набор с фото каталога без фона: прозрачный webp. Фон белый, изредка чёрный."""
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    k = side * 2 / max(img.shape[:2])
    if k < 1:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    img = cv2.copyMakeBorder(img, 1, 1, 1, 1, cv2.BORDER_REPLICATE)
    dark = np.median(np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]])) < 128
    plain = img.max(2) <= 3 if dark else img.min(2) >= 250
    n, lab, stat, _ = cv2.connectedComponentsWithStats(plain.astype(np.uint8), connectivity=4)
    back = np.zeros(n, bool)
    back[np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))] = True
    if not dark:  # просветы внутри набора; белые детали чисто белыми не бывают
        pure = np.bincount(lab.ravel(), (img.min(2) >= 254).ravel(), n) / np.maximum(1, stat[:, 4])
        back |= (stat[:, 4] > lab.size * 0.0004) & (pure > 0.9)
    back[0] = False
    alpha = np.where(back[lab], 0, 255).astype(np.uint8)
    alpha = cv2.GaussianBlur(cv2.erode(alpha, np.ones((3, 3), np.uint8)), (3, 3), 0)
    x, y, w, h = cv2.boundingRect((alpha > 40).astype(np.uint8))
    out = np.dstack([img, alpha])[y : y + h, x : x + w]
    k = side / max(w, h)
    if k < 1:
        out = cv2.resize(out, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    return cv2.imencode(".webp", out, [cv2.IMWRITE_WEBP_QUALITY, 85])[1].tobytes()
