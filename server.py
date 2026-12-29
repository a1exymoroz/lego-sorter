"""Лего-сортировщик: домашний сервер. Запуск: start.bat, дальше открыть адрес с телефона."""
import base64
import collections
import functools
import json
import lzma
import math
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).parent
DATA = HERE / "data"
CATALOG = DATA / "rb.db"  # каталог Rebrickable: все наборы и детали, только чтение
MINE = DATA / "my.db"  # наши наборы и что уже найдено
CATALOG_URL = "https://github.com/ojuuji/rb.db/releases/download/latest-v10/rb.db.xz"
PORT = 8070
SECURE_PORT = 8071  # камеру в браузере телефон включает только по https

SCHEMA = """
create table if not exists sets(set_num text primary key, name text not null, year int, img text,
    box int not null unique, status text not null default 'need' check(status in ('need', 'built', 'skip')));
create table if not exists need(set_num text not null, part_num text not null, color_id int not null, qty int not null,
    have int not null default 0 check(have between 0 and qty), img text, primary key(set_num, part_num, color_id));
create index if not exists need_part on need(part_num, color_id);
create table if not exists closet(part_num text not null, color_id int not null, qty int not null check(qty >= 0), img text,
    primary key(part_num, color_id));
create table if not exists shapes(part_num text not null, source text not null, vec blob not null, color_id int, lab blob,
    primary key(part_num, source));
create table if not exists shots(id integer primary key, state text not null);
create table if not exists cabinet(slot integer primary key, drawer int not null);
create table if not exists gone(set_num text primary key);
create table if not exists money(set_num text primary key, paid int check(paid >= 0), sold int check(sold >= 0));
create table if not exists settings(name text primary key, value text not null);
"""

# Отделения: по форме и размеру, а не по цвету. Красную пластину среди пластин видно сразу, а нужную форму в куче красного — нет.
# Вместимость считали по всем деталям 56 наборов: штифты и соединители в лоток не помещаются, большому нужно своё место.
DRAWERS = [
    # нижний ящик: обычное Лего
    ("Кирпичики", "Обычные высокие кубики, в том числе с пупырышками сбоку"),
    ("Узкие пластины", "Плоские с одним рядом пупырышков, короче 8"),
    ("Широкие пластины", "Плоские с двумя рядами пупырышков и больше, меньше чем 4×6"),
    ("Пластины с секретом", "Плоские с зажимом, ручкой, уголком или шариком"),
    ("Гладкие плитки", "Плоские без пупырышков, любой формы"),
    ("Прямые скосы", "Крыши и горки с ровным склоном"),
    ("Изогнутые", "Закруглённые кирпичики и клинья"),
    ("Круглые и конусы", "Кружки, цилиндры, тарелки, конусы"),
    ("Окна, двери, стенки", "Рамы, стёкла и тонкие стенки"),
    ("Петли, палочки, решётки", "Всё, что открывается или держится в руке человечка, и заборы"),
    ("Человечки и их вещи", "Головы, тела, ноги, причёски, шлемы, кружки, инструменты"),
    ("Машины", "Стёкла кабин, крылья, сиденья, рули"),
    ("Звери и остальное", "Животные, флаги, коробочки. Наклейки уберите в папку, Дупло держите отдельно"),
    # второй ящик: Техник и большие детали
    ("Большие плоские", "Пластины и плитки от 8 пупырышков в длину или от 4×6"),
    ("Большие объёмные", "Высокие детали от 8 пупырышков в длину или от 4×6. Корабли и большое крыло сюда не войдут, держите их рядом"),
    ("Длинные балки и оси", "Балки от 9 дырок, оси от 7 пупырышков, шланги и верёвки"),
    ("Балки до 5 дырок", "Короткие детали с рядом дырок, прямые и углом"),
    ("Балки на 6–8 дырок", "Средние детали с рядом дырок и рамки"),
    ("Панели Техник", "Гладкие бока и крылья машин Техник"),
    ("Колёса и шины", "Шины и диски, кроме самых маленьких"),
    ("Соединители", "Детали с дырками и штырями в разные стороны"),
    ("Короткие штифты", "Чёрные круглые штырьки длиной в 2 пупырышка"),
    ("Длинные штифты", "Штырьки длиной в 3 пупырышка и с шариком"),
    ("Штифты с осью", "Половина круглая, половина с крестиком, чаще синие"),
    ("Шестерни и механизмы", "Зубчатые колёса, гусеницы, рули, поршни"),
    # лоток с деталями Техник
    ("Оси на 4–6", "Палочки с крестиком на торце, длиной в 4–6 пупырышков"),
    ("Втулки", "Колечки, которые надевают на ось"),
    ("Маленькие колёса", "Не больше двух пупырышков в ширину"),
    ("Муфты", "Короткие трубочки, которые соединяют оси и штифты"),
    ("Половинки штифтов", "Самые короткие штырьки и шарики на оси"),
    ("Оси на 3", "Палочки с крестиком, длиной в 3 пупырышка"),
    ("Оси на 2", "Короткие палочки с насечками, чаще красные"),
    # лоток с мелочью 1×1
    ("Круглые плитки 1×1", "Гладкие кружочки, в том числе с рисунком"),
    ("Маленькие скосы 1×1", "Горки размером с один пупырышек"),
    ("Цветы, когти, кристаллы", "Мелкие украшения"),
    ("Пластины 1×1", "Квадратики с одним пупырышком"),
    ("Пластины 1×1 с секретом", "С зажимом, ручкой, зубом или уголком"),
    ("Кирпичики 1×1 и конусы", "Высокие, размером с один пупырышек"),
    ("Круглые пластины 1×1", "Кружочки с пупырышком"),
    ("Плитки 1×1", "Гладкие квадратики, четвертинки, половинки, сердечки"),
]
DRAWER = {name: i for i, (name, _) in enumerate(DRAWERS)}

# Что где лежит, по порядку отделений на рисунке: нижний ящик, второй ящик, два лотка. None — свободное.
# shortcut: сами перегородки нарисованы в index.html под один комод. Сделать настройку, если программой займутся другие люди
CABINET = [
    "Окна, двери, стенки", "Петли, палочки, решётки", "Звери и остальное", "Круглые и конусы", "Узкие пластины", "Человечки и их вещи", "Гладкие плитки", "Изогнутые", "Широкие пластины",
    "Пластины с секретом", "Прямые скосы", "Кирпичики", "Машины",
    "Балки до 5 дырок", "Длинные балки и оси", "Соединители", "Шестерни и механизмы", "Балки на 6–8 дырок", "Штифты с осью", "Длинные штифты", "Короткие штифты",
    "Панели Техник", "Большие объёмные", "Большие плоские", "Колёса и шины",
    "Оси на 4–6", "Втулки", "Маленькие колёса", "Муфты", "Половинки штифтов", "Оси на 3", None, "Оси на 2",
    "Круглые плитки 1×1", "Маленькие скосы 1×1", "Цветы, когти, кристаллы", "Пластины 1×1", "Пластины 1×1 с секретом", "Кирпичики 1×1 и конусы", "Круглые пластины 1×1", "Плитки 1×1",
]  # fmt: skip
CABINET = [DRAWER.get(name, -1) for name in CABINET]

# Мелочь для лотка 1×1 узнаём по названию в каталоге: подходит первое совпадение
TINY = [
    ("Круглые плитки 1×1", r"Tile Round 1 x 1\b(?! (Quarter|Half))"),
    ("Маленькие скосы 1×1", r"(Brick Sloped|Slope) .*\b1 x 1\b(?! x [2-9](?!/))"),
    ("Цветы, когти, кристаллы", r"Plant, (Flower|Plate 1 x 1)|Rock 1 x 1|(Animal|Creature)( / Creature)? Body Part"),
    ("Пластины 1×1", r"Plate 1 x 1\b"),
    ("Пластины 1×1 с секретом", r"(Plate Special|Bracket|Tile Special)( Round)? 1 x 1\b"),
    ("Кирпичики 1×1 и конусы", r"(Technic Brick|Brick|Cone)( Special| Round,?| Curved)?( Quarter)? 1 x 1\b(?! x [2-9])"),
    ("Круглые пластины 1×1", r"Plate Round 1 x 1\b"),
    ("Плитки 1×1", r"Tile( Round)? 1 x 1\b|Tile .*Heart"),
]


def size_of(name):
    """Ширина и длина в пупырышках из названия: «Plate 2 x 10» → (2, 10), «Technic Axle 5» → (1, 5)."""
    name = re.sub(r"(?:(\d+) )?\b(\d)/(\d)\b", lambda m: str(round(int(m[1] or 0) + int(m[2]) / int(m[3]), 2)), name)
    number = r"(\d+(?:\.\d+)?)"
    if m := re.search(f"{number} x {number}", name):
        return tuple(sorted((float(m[1]), float(m[2]))))
    m = re.search(rf"\b{number}L\b|Axle {number}", name)
    return (1, float(m[1] or m[2])) if m else (0, 0)


@functools.lru_cache(None)
def drawer_of(name, cat):
    """Отделение для детали. cat — вид детали в каталоге Rebrickable."""
    wide, long = size_of(name)
    has = lambda pattern: re.match(pattern, name)
    big = long >= 8 or wide * long >= 24
    if cat == 29:
        kind = "Маленькие колёса" if has(r"(Wheel|Tyre)\D*(\d|1[0-5])(\.\d+)?(mm| x )") else "Колёса и шины"
    elif cat == 46:
        kind = "Оси на 2" if long == 2 else "Оси на 3" if long == 3 else "Оси на 4–6" if long <= 6 else "Длинные балки и оси"
    elif cat == 53:
        if has(r"Technic Pin (1/2|3/4)|Technic Axle Towball"):
            kind = "Половинки штифтов"
        elif has(r"Technic Axle Pin 3L|Technic Pin (Long|3)|.*Towball"):
            kind = "Длинные штифты"
        else:
            kind = "Штифты с осью" if has("Technic Axle Pin") else "Короткие штифты"
    elif cat == 54:
        kind = "Втулки"
    elif cat == 12:
        kind = "Муфты" if has(r"Technic (Pin Connector Round|Axle Connector|Driving)") else "Соединители"
    elif cat in (22, 25, 26, 44, 52):
        kind = "Шестерни и механизмы"
    elif cat in (30, 31, 45):
        kind = "Длинные балки и оси"
    elif cat in (8, 51, 55):
        kind = "Длинные балки и оси" if long >= 9 else "Балки до 5 дырок" if long <= 5 else "Балки на 6–8 дырок"
    elif cat == 40:
        kind = "Панели Техник"
    elif cat in (13, 27, 59, 60, 61, 62, 63, 64, 65, 68, 70, 71, 72, 73):
        kind = "Человечки и их вещи"
    elif cat in (4, 57, 58):
        kind = "Звери и остальное"
    elif tiny := next((k for k, pattern in TINY if has(pattern)), None):
        kind = tiny
    elif cat in (35, 36, 41, 47):
        kind = "Большие объёмные" if long >= 20 else "Машины"
    elif big or cat == 1:
        kind = "Большие плоские" if cat in (1, 9, 14, 15, 18, 19, 21, 49, 67) else "Большие объёмные"
    elif cat in (14, 49):
        kind = "Узкие пластины" if wide == 1 else "Широкие пластины"
    else:
        kinds = {5: 0, 11: 0, 9: 3, 15: 4, 19: 4, 67: 4, 3: 5, 6: 6, 37: 6, 20: 7, 21: 7, 16: 8, 23: 8, 18: 9, 32: 9, 34: 9}
        return kinds.get(cat, DRAWER["Звери и остальное"])
    return DRAWER[kind]


COLORS_RU = {
    "Black": "чёрный", "White": "белый", "Red": "красный", "Blue": "синий", "Yellow": "жёлтый", "Green": "зелёный",
    "Orange": "оранжевый", "Tan": "бежевый", "Dark Tan": "тёмно-бежевый", "Brown": "коричневый",
    "Reddish Brown": "коричневый", "Dark Brown": "тёмно-коричневый", "Light Bluish Gray": "светло-серый",
    "Dark Bluish Gray": "тёмно-серый", "Light Gray": "светло-серый (старый)", "Dark Gray": "тёмно-серый (старый)",
    "Dark Red": "тёмно-красный", "Dark Blue": "тёмно-синий", "Dark Green": "тёмно-зелёный", "Dark Orange": "тёмно-оранжевый",
    "Medium Azure": "голубой", "Dark Azure": "лазурный", "Medium Blue": "голубой", "Bright Light Blue": "светло-голубой",
    "Light Aqua": "бледно-бирюзовый", "Dark Turquoise": "бирюзовый", "Sand Blue": "серо-синий", "Sand Green": "серо-зелёный",
    "Lime": "салатовый", "Yellowish Green": "бледно-салатовый", "Olive Green": "оливковый", "Bright Green": "ярко-зелёный",
    "Bright Light Yellow": "светло-жёлтый", "Bright Light Orange": "жёлто-оранжевый", "Bright Pink": "розовый",
    "Dark Pink": "тёмно-розовый", "Magenta": "малиновый", "Coral": "коралловый", "Dark Purple": "фиолетовый",
    "Medium Lavender": "сиреневый", "Lavender": "светло-сиреневый", "Medium Nougat": "карамельный", "Nougat": "телесный тёмный",
    "Light Nougat": "телесный", "Flat Silver": "серебристый", "Metallic Silver": "серебряный", "Pearl Gold": "золотистый",
    "Metallic Gold": "золотой", "Pearl Dark Gray": "тёмный металлик", "Trans-Clear": "прозрачный", "Trans-Black": "прозрачный чёрный",
    "Trans-Red": "прозрачный красный", "Trans-Orange": "прозрачный оранжевый", "Trans-Yellow": "прозрачный жёлтый",
    "Trans-Green": "прозрачный зелёный", "Trans-Bright Green": "прозрачный ярко-зелёный", "Trans-Neon Green": "прозрачный неоново-зелёный",
    "Trans-Light Blue": "прозрачный голубой", "Trans-Dark Blue": "прозрачный синий", "Trans-Neon Orange": "прозрачный неоново-оранжевый",
    "Trans-Purple": "прозрачный фиолетовый", "Trans-Dark Pink": "прозрачный розовый", "[No Color/Any Color]": "разноцветный",
    "Trans-Brown": "прозрачный коричневый", "Pearl Titanium": "титановый", "Reddish Orange": "красно-оранжевый",
    "Pearl Light Gray": "светлый металлик", "Vibrant Yellow": "ярко-жёлтый", "Glow in Dark White": "светящийся белый",
    "Chrome Gold": "зеркальный золотой", "Chrome Silver": "зеркальный серебряный", "Trans-Medium Blue": "прозрачный синеватый",
    "Opal Trans-Clear": "перламутровый прозрачный", "Opal Trans-Light Blue": "перламутровый голубой",
    "Medium Brown": "светло-коричневый", "Warm Tan": "тёплый бежевый", "Opal Trans-Purple": "перламутровый фиолетовый", "Opal Trans-Dark Pink": "перламутровый розовый",
}  # fmt: skip


class Oops(Exception):
    """Ошибка, которую показываем человеку как есть."""


def db():
    con = sqlite3.connect(MINE.as_uri(), uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("attach database ? as rb", (CATALOG.as_uri() + "?mode=ro",))
    return con


def dicts(rows):
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- наборы


def main_number(con):
    """Функция «номер отливки → основной номер»: одинаковые детали с разными номерами отливок считаем одной."""
    same = dict(con.execute("select child_part_num, parent_part_num from rb.part_rels_resolved"))

    def find(p):
        for _ in range(4):
            if p not in same:
                break
            p = same[p]
        return p

    return find


def inventory(con, set_num):
    """Детали набора вместе с человечками."""
    main_num = main_number(con)
    total, img = collections.Counter(), {}
    for part, color, qty, url in con.execute(
        """with inv as (select id from rb.inventories where set_num = :s and version = 1)
        select part_num, color_id, quantity, img_url from rb.inventory_parts join inv on inventory_id = id where not is_spare
        union all select part_num, color_id, m.quantity * p.quantity, p.img_url from rb.inventory_minifigs m join inv on m.inventory_id = inv.id
        join rb.inventories f on f.set_num = m.fig_num join rb.inventory_parts p on p.inventory_id = f.id where not p.is_spare""",
        {"s": set_num},
    ):
        key = (main_num(part), color)
        total[key] += qty
        img[key] = img.get(key) or url
    return [(set_num, p, c, n, img[p, c]) for (p, c), n in total.items()]


def add_set(con, set_num):
    """Добавляет набор; комплект из нескольких наборов раскладывает на них. Возвращает номера добавленных."""
    row = con.execute("select * from rb.sets where set_num = ?", (set_num,)).fetchone()
    if not row or con.execute("select 1 from sets where set_num = ?", (set_num,)).fetchone():
        return []
    added = []
    for (inner,) in con.execute(
        "select s.set_num from rb.inventory_sets s join rb.inventories i on i.id = s.inventory_id where i.set_num = ? and version = 1", (set_num,)
    ).fetchall():
        added += add_set(con, inner)
    parts = inventory(con, set_num)
    if parts or not added:
        box = con.execute("select min(n) from (select 1 n union select box + 1 from sets) where n not in (select box from sets)").fetchone()[0]
        con.execute("insert into sets(set_num, name, year, img, box) values(?, ?, ?, ?, ?)", (set_num, row["name"], row["year"], row["img_url"], box))
        con.executemany("insert into need(set_num, part_num, color_id, qty, img) values(?, ?, ?, ?, ?)", parts)
        added.append(set_num)
    return added


def add_sets(con, text):
    """Любой текст с номерами наборов → что добавили, что уже было, чего нет в каталоге."""
    out = {"added": [], "known": [], "missing": []}
    # В списке с сайта LEGO номера стоят после решётки, а рядом годы и число деталей: их за наборы не принимаем.
    nums = re.findall(r"#(\d{3,7})", text) or re.findall(r"(?<![\d-])\d{3,7}(?:-\d{1,2})?(?![\d-])", text)
    for num in dict.fromkeys(nums):
        full = num if "-" in num else num + "-1"
        if con.execute("select 1 from sets where set_num = ?", (full,)).fetchone():
            out["known"].append(num)
        elif added := add_set(con, full):
            out["added"] += added
        else:
            out["missing"].append(num)
    return out


def series(themes, theme):
    """Серия набора: самый верхний раздел каталога. Адвент-календари лежат в «Seasonal → Advent», их серия на шаг ниже."""
    name = ""
    while theme in themes and themes[theme][0] not in ("Seasonal", "Advent"):
        name, theme = themes[theme]
    return "Minions" if name.startswith("Despicable Me") else name


def list_sets(con):
    themes = {i: (name, parent) for i, name, parent in con.execute("select id, name, parent_id from rb.themes")}
    rows = con.execute(
        """select s.*, coalesce(sum(qty), 0) total, coalesce(sum(have), 0) have,
        (select theme_id from rb.sets r where r.set_num = s.set_num) theme
        from sets s left join need using(set_num) group by set_num order by box"""
    )
    gone = {n for n, in con.execute("select set_num from gone")}
    money = {m.pop("set_num"): m for m in dicts(con.execute("select set_num, paid, sold, about, sold_year from money"))}
    return [r | {"series": series(themes, r["theme"])} | money.get(r["set_num"], {"paid": None, "sold": None, "about": 0, "sold_year": None}) | ({"status": "gone"} if r["set_num"] in gone else {}) for r in dicts(rows)]


def describe(con, rows):
    """Дописывает к деталям название, цвет по-русски, ящик и номер LEGO."""
    out = []
    for r in dicts(rows):
        name, cat = con.execute("select name, part_cat_id from rb.parts where part_num = ?", (r["part_num"],)).fetchone()
        color, rgb = con.execute("select name, rgb from rb.colors where id = ?", (r["color_id"],)).fetchone()
        # У каталога один номер на все отливки, а LEGO новым даёт свой. На деталях с рисунком выбит обычный номер формы.
        element = re.search(r"/elements/(\d+)\.", r["img"] or "")
        lego = element and con.execute("select design_id from rb.elements where element_id = ?", (element[1],)).fetchone()
        plain = re.match(r"\d*", r["part_num"])[0] or r["part_num"]
        number = str(lego[0]) if lego and lego[0] and not re.search("pr|pat", r["part_num"]) else plain
        out.append(r | {"name": name, "number": number, "color": COLORS_RU.get(color, color), "rgb": rgb, "drawer": drawer_of(name, cat)})
    return out


def by_number(con, num):
    """Номер с самой детали (3023) или из списка в инструкции (302323) → такие детали наших наборов."""
    num, main_num = re.sub("[^0-9a-z]", "", num.lower()), main_number(con)
    if not num:
        return []
    exact = {(main_num(p), c) for p, c in con.execute("select part_num, color_id from rb.elements where element_id = ?", (num,))}
    # На 3069b выбито 3069, у деталей с рисунком номер длиннее, а у новой отливки LEGO меняет номер формы.
    same = con.execute(
        "select part_num from rb.parts where part_num = ?1 or part_num glob ?1 || '[^0-9]*' union select part_num from rb.elements where design_id = ?1", (num,)
    )
    shapes = {main_num(p) for (p,) in same}
    rows = con.execute("select part_num, color_id, min(img) img from need group by 1, 2").fetchall()
    return describe(con, [r for r in rows if (r["part_num"], r["color_id"]) in exact or r["part_num"] in shapes])


def set_parts(con, set_num):
    rows = con.execute(
        """select n.*, coalesce(c.qty, 0) closet from need n left join closet c using(part_num, color_id) where set_num = ?""", (set_num,)
    )
    return sorted(describe(con, rows), key=lambda r: (r["drawer"], r["name"], r["color"]))


# ---------------------------------------------------------------- куда положить


def where(con, items):
    """Для каждой детали — наборы, где она нужна. Первым идёт тот, которому осталось меньше всего: так быстрее
    появляются полностью собранные наборы. Пустой список — в шкаф. Одинаковые детали с одного фото не обещаем дважды."""
    promised, out = collections.Counter(), []
    for it in items:
        key = (it["part_num"], it["color_id"])
        places = [
            dict(r)
            for r in con.execute(
                """select n.set_num, s.box, s.name, s.img, n.qty - n.have left_ from need n join sets s using(set_num)
                where n.part_num = ? and n.color_id = ? and s.status = 'need' and n.have < n.qty
                order by (select sum(qty - have) from need where set_num = n.set_num), s.box""",
                key,
            )
            if r["left_"] > promised[key + (r["set_num"],)]
        ]
        chosen = next((p for p in places if p["set_num"] == it.get("set_num")), places[0] if places else None)
        if chosen and it.get("set_num") != "closet":
            promised[key + (chosen["set_num"],)] += 1
        out.append(places)
    return out


def put(con, part_num, color_id, place, n):
    """Кладёт (n > 0) или забирает (n < 0) детали. place — номер набора или 'closet'."""
    if place == "closet":
        con.execute(
            """insert into closet select ?1, ?2, 0, (select img from need where part_num = ?1 and color_id = ?2 limit 1)
            where not exists (select 1 from closet where part_num = ?1 and color_id = ?2)""",
            (part_num, color_id),
        )
        sql = "update closet set qty = qty + ?3 where part_num = ?1 and color_id = ?2 and qty + ?3 >= 0"
        args = (part_num, color_id, n)
    else:
        sql = "update need set have = have + ?3 where part_num = ?1 and color_id = ?2 and set_num = ?4 and have + ?3 between 0 and qty"
        args = (part_num, color_id, n, place)
    if not con.execute(sql, args).rowcount:
        raise Oops("В этом наборе такой детали уже хватает" if n > 0 else "Столько деталей тут нет")


def by_set(con):
    """Как разбираем: раскладываем по видам в комод (0, сначала так) или сразу по наборам (1). Общее для телефона и компьютера."""
    return con.execute("pragma user_version").fetchone()[0] == 1


def cabinet(con):
    mine = [r[0] for r in con.execute("select drawer from cabinet order by slot")]
    return mine + CABINET[len(mine) :]


def swap(con, a, b):
    slots = [*cabinet(con)]
    if not {a, b} <= set(range(len(slots))):
        raise Oops("Такого отделения нет")
    slots[a], slots[b] = slots[b], slots[a]
    con.executemany("insert or replace into cabinet values(?, ?)", enumerate(slots))


tops = {}  # год набора: самый большой номер, который LEGO к тому времени выдала


def booklet_numbers(con, num, parts):
    """Номера деталей как в конце бумажной инструкции: у LEGO это деталь вместе с цветом.
    shortcut: из нескольких номеров берём последний, выданный к году набора, на 71816 так совпал 41 из 45."""
    row = con.execute("select year from sets where set_num = ?", (num,)).fetchone()
    if not row:
        return parts
    if row[0] not in tops:  # редкие детали с единственным номером; верхние 3% вышли позже самого набора
        ids = [i for i, in con.execute(
            """select max(element_id) top from (select distinct part_num, color_id from rb.sets s join rb.inventories i on i.set_num = s.set_num
            join rb.inventory_parts on inventory_id = i.id where year = ?) join rb.elements using(part_num, color_id)
            where element_id < 9000000 group by part_num, color_id having count(*) = 1 order by top desc""", (row[0],))]
        tops[row[0]] = ids[len(ids) // 33] if ids else 0
    for p in parts:
        ids = [i for i, in con.execute("select element_id from rb.elements where part_num = ? and color_id = ?", (p["part_num"], p["color_id"]))]
        p["element"] = max((i for i in ids if i <= tops[row[0]]), default=min(ids, default=None))
    return parts


def closet(con):
    items = describe(con, con.execute("select * from closet where qty > 0"))
    expected = collections.Counter()
    for name, cat, n in con.execute(
        """select p.name, part_cat_id, sum(qty - have) from need join sets using(set_num) join rb.parts p using(part_num)
        where status = 'skip' or (status = 'need' and not ?) group by part_num""",
        (by_set(con),),
    ):
        expected[drawer_of(name, cat)] += n
    slots, examples = cabinet(con), collections.defaultdict(list)
    for name, cat, img in con.execute("select name, part_cat_id, min(img) from need join rb.parts using(part_num) where img > '' group by part_num order by sum(qty) desc"):
        examples[drawer_of(name, cat)].append(img)
    return [
        {"name": name, "tip": tip, "expected": expected[i], "items": [r for r in items if r["drawer"] == i], "slot": slots.index(i), "examples": examples[i][:8]}
        for i, (name, tip) in enumerate(DRAWERS)
    ]


# ---------------------------------------------------------------- распознавание

progress = {"done": 0, "total": 0, "error": ""}
gallery = None  # эталоны в памяти: (номера деталей, номер детали для каждой строки, матрица, цвета, поправка для фото)
seen = collections.OrderedDict()  # детали с последних фото: серый квадрат, цвет, вырезка, варианты
index_lock = threading.Lock()


def reference_picture(con, part_num):
    """Картинка для эталона и её цвет: лучше официальная и светлая, на чёрной детали не видно граней."""
    rows = con.execute(
        """select img_url, color_id, rgb from rb.inventory_parts join rb.colors c on c.id = color_id
        where part_num = ? and img_url is not null and not is_trans group by img_url""",
        (part_num,),
    ).fetchall() or con.execute("select img, color_id, 'FFFFFF' from need where part_num = ? and img is not null", (part_num,)).fetchall()
    light = lambda rgb: sum(int(rgb[i : i + 2], 16) * w for i, w in ((0, 0.3), (2, 0.59), (4, 0.11)))
    return tuple(min(rows, key=lambda r: ("/elements/" not in r[0], abs(light(r[2]) - 165))))[:2] if rows else None


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "lego-sorter"})
    return urllib.request.urlopen(req, timeout=20).read()


def index_shapes():
    """Фоном готовит эталоны для новых деталей. Прерванное продолжится при следующем запуске или добавлении набора."""
    import vision

    with index_lock:
        con = db()
        todo = [r[0] for r in con.execute("select distinct part_num from need where part_num not in (select part_num from shapes)")]
        pics = {p: found for p in todo if (found := reference_picture(con, p))}
        progress.update(done=0, total=len(pics), error="")

        def job(item):
            try:
                return item[0], fetch(item[1][0])
            except OSError as e:
                return item[0], e

        with ThreadPoolExecutor(6) as pool:
            for part, jpeg in pool.map(job, pics.items()):
                try:
                    if isinstance(jpeg, OSError):
                        raise jpeg
                    vec, tone = vision.reference(jpeg)
                    row = (part, vec.astype("float16").tobytes(), pics[part][1], tone.astype("float32").tobytes())
                    con.execute("insert into shapes values(?, 'catalog', ?, ?, ?)", row)
                    con.commit()
                except Exception as e:  # одна плохая картинка не должна остановить остальные
                    progress["error"] = f"{part}: {e}"
                progress["done"] += 1
        load_gallery(con)
        con.close()


def load_gallery(con):
    global gallery
    import numpy as np
    import vision

    pos, owner, rows, lessons, pictures = {}, [], [], [], collections.defaultdict(list)
    for part, source, vec, color, tone in con.execute("select part_num, source, vec, color_id, lab from shapes"):
        i, tone = pos.setdefault(part, len(pos)), np.frombuffer(tone, np.float32)
        v = np.frombuffer(vec, np.float16).reshape(-1, 768).astype(np.float32)
        if source == "catalog":
            owner += [i] * len(v)
            rows.append(v)
            pictures[color].append(tone)
        else:
            lessons.append((i, v, tone, color))
    if not rows:
        gallery = None
        return
    # Цвет сравниваем с тем, каким он выходит на картинках; где картинок мало, берём справочник с поправкой на тени.
    ids, rgb = zip(*con.execute("select id, rgb from rb.colors"))
    book = vision.lab([[int(c[i : i + 2], 16) for i in (4, 2, 0)] for c in rgb]) * (0.66, 0.85, 0.8) + (17, 0, 0)
    tones = dict(zip(ids, book)) | {c: np.median(v, 0) for c, v in pictures.items() if len(v) > 2}
    owner, rows, tune = np.array(owner), np.concatenate(rows), lambda prints, labs: (prints, labs)
    mine = [v for _, v, _, _ in lessons]
    if len({i for i, *_ in lessons}) >= ENOUGH:
        rows, mine, tune = vision.study(rows, owner, [(i, v, tone, tones[color]) for i, v, tone, color in lessons])
        mine = [mine]
    # Сами ответы тоже становятся эталонами: ту же деталь на следующем фото узнаем по прошлому.
    owner = np.concatenate([owner, *([i] * len(v) for i, v, _, _ in lessons)])
    gallery = (pos, owner, np.concatenate([rows, *mine]), tones, tune)


COLOR_WEIGHT = 0.005  # сколько «похожести формы» стоит одна единица разницы цвета (Lab)
ENOUGH = 6  # с какого числа разных деталей, названных человеком, начинаем доучиваться: раньше это не помогает
SURE = 0.07  # если отрыв первого варианта от второго меньше, спрашиваем человека (в замере при большем верны 99 % ответов)


def seen_size(name):
    """«Brick 2 x 8» → от и до скольких пупырышков в длину она кажется на фото. Размера в названии нет → nan."""
    m = re.search(r"(?<![\d/.-])(\d+(?: \d/\d)?) x (\d+(?: \d/\d)?)(?: x (\d/\d|\d+(?: \d/\d)?))?", name.split(" with ")[0])
    if not m or re.match("Duplo|Tyre|Wheel(?! Arch)", name):  # у колёс размер в миллиметрах, у Duplo свои пупырышки
        return math.nan, math.nan
    sides = [float(sum(map(Fraction, s.split()))) for s in m.groups("1/3" if name.startswith(("Plate", "Tile")) else "1")]
    a, b, c = sorted((sides[0], sides[1], 1.2 * sides[2]), reverse=True)  # кирпичик выше пупырышка в 1,2 раза
    return max(0.7 * (a + c), b), math.hypot(a, b)


def find(jpeg):
    """Снимок и найденные на нём детали."""
    import cv2
    import numpy as np
    import vision

    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise Oops("Это не похоже на фото")
    if gallery is None:
        raise Oops("Сначала добавьте наборы и дождитесь, пока подготовятся картинки деталей")
    return img, vision.find_parts(img)


def set_status(con, num, status):
    """«Был у нас» (gone): набор помним, но деталей у нас нет. В sets он как собранный: его детали не ищем и в шкаф не ждём."""
    con.execute("update sets set status = ? where set_num = ?", ("built" if status == "gone" else status, num))
    con.execute("delete from gone where set_num = ?", (num,))
    if status == "gone":
        con.execute("insert into gone select set_num from sets where set_num = ?", (num,))


def set_money(con, num, field, text):
    """Сколько заплатили (paid) или выручили (sold), в копейках. Пусто — не знаем, 0 в sold — отдали бесплатно."""
    if field not in ("paid", "sold"):
        raise Oops("Не понимаю, что записать")
    m = re.fullmatch(r"(\d{1,7})(?:[.,](\d{1,2}))?|", re.sub(r"\s", "", text), re.ASCII)
    if not m:
        raise Oops("Напишите сумму цифрами, например 199,99")
    value = int(m[1]) * 100 + int((m[2] or "0").ljust(2, "0")) if m[1] else None
    con.execute("insert or ignore into money(set_num) select set_num from sets where set_num = ?", (num,))
    if field == "paid":
        con.execute("update money set paid = ?, about = 0 where set_num = ?", (value, num))
    else:  # год продажи нужен для курса; поправили сумму позже, год остаётся прежним
        year = time.localtime().tm_year
        con.execute("update money set sold = ?1, sold_year = iif(?1 is null, null, coalesce(sold_year, ?2)) where set_num = ?3", (value, year, num))
    return dict(con.execute("select paid, sold, about, sold_year from money where set_num = ?", (num,)).fetchone() or {})


# Сколько злотых стоила единица валюты в среднем за год: евро и доллар по НБП, рубль по Банку России.
# shortcut: новый год дописывать руками, до тех пор берётся последний известный
RATES = {
    2015: (4.1843, 3.7730, 0.06160), 2016: (4.3637, 3.9435, 0.05896), 2017: (4.2583, 3.7782, 0.06442),
    2018: (4.2617, 3.6117, 0.05752), 2019: (4.2988, 3.8399, 0.05944), 2020: (4.4449, 3.8978, 0.05369),
    2021: (4.5670, 3.8647, 0.05242), 2022: (4.6876, 4.4615, 0.06473), 2023: (4.5437, 4.2030, 0.04873),
    2024: (4.3065, 3.9799, 0.04296), 2025: (4.2402, 3.7588, 0.04512), 2026: (4.3061, 3.7579, 0.04735),
}
CURRENCY = ("zł", "₽", "$", "€")


def currency(con):
    """Чем показывать суммы. Хранятся они всегда в злотых."""
    value = (con.execute("select value from settings where name = 'currency'").fetchone() or [""])[0]
    return value if value in CURRENCY else "zł"


def ours(con):
    """Детали, которые могут попасться в коробке: всех наборов, кроме бывших."""
    return con.execute(
        """select part_num, color_id, min(img) img, name from need join rb.parts using(part_num)
        where set_num not in (select set_num from gone) group by 1, 2"""
    ).fetchall()


def rate(con, found):
    """Детали наших наборов и насколько каждая найденная на них похожа."""
    import numpy as np
    import vision

    pos, owner, rows, tones, tune = gallery
    pairs = [r for r in ours(con) if r["part_num"] in pos]
    if not pairs:
        raise Oops("Все наборы отмечены «Был у нас», узнавать нечего")
    shape_i = np.array([pos[r["part_num"]] for r in pairs])
    colors = np.stack([tones[r["color_id"]] for r in pairs])
    prints, labs = tune(vision.fingerprints([f["square"] for f in found]), np.stack([f["lab"] for f in found]))
    sims = np.full((len(pos), len(found)), -1.0, np.float32)
    np.maximum.at(sims, owner, rows @ prints.T)
    return pairs, sims[shape_i].T - COLOR_WEIGHT * np.linalg.norm(colors[None] - labs[:, None], axis=2)


def recognize(con, jpeg, variants=100):
    """Фото → детали с вариантами ответа. Ищем только среди деталей наших наборов."""
    import numpy as np
    import vision

    img, found = find(jpeg)
    if not found:
        raise Oops("Не вижу деталей. Разложите их на светлом листе, чтобы не касались друг друга")
    pairs, scores = rate(con, found)
    scores = vision.same_scale(scores, [f["length"] for f in found], [seen_size(r["name"]) for r in pairs])
    out = []
    for f, score in zip(found, scores):
        best = np.argsort(-score)[:variants]
        options = describe(con, [pairs[j] for j in best])
        token = secrets.token_hex(6)
        remember(token, img, f["box"], f["square"], f["lab"], options)
        unsure = len(best) > 1 and bool(score[best[0]] - score[best[1]] < SURE)
        out.append({"id": token, "box": f["box"], "unsure": unsure, "variants": options})
    return {"width": img.shape[1], "height": img.shape[0], "parts": out}


live = collections.OrderedDict()  # детали перед живой камерой: оценки по кадрам и цвет


def look(con, token, jpeg):
    """Кадр живой камеры. Оценки одной детали с разных сторон складываем: вместе они надёжнее одного снимка."""
    import numpy as np

    img, found = find(jpeg)
    h, w = img.shape[:2]
    off = lambda f: math.hypot(f["box"][0] + f["box"][2] / 2 - w / 2, f["box"][1] + f["box"][3] / 2 - h / 2)
    part = min(found, key=off, default=None)
    if not part or off(part) > 0.3 * min(h, w):
        return {"box": None}
    pairs, scores = rate(con, [part])
    old = live.get(token)
    # shortcut: другую деталь замечаем только по цвету, для похожих есть кнопка «Другая деталь». Следить за движением, если будут путаться
    if not old or len(old["scores"][0]) != len(pairs) or np.linalg.norm(old["lab"] - part["lab"]) > 30:
        token, old = secrets.token_hex(6), {"scores": [], "views": [], "lab": part["lab"]}
        live[token] = old
        while len(live) > 20:
            live.popitem(last=False)
    old["scores"] = [*old["scores"], scores[0]][-12:]
    score = np.mean(old["scores"], 0)
    best = np.argsort(-score)[:30]
    options = describe(con, [pairs[j] for j in best])
    remember(token, img, part["box"], part["square"], part["lab"], options)
    old["views"] = [*old["views"], seen[token]][-5:]  # эти же пять кадров показывает страница перед «Запомнить»
    # Один кадр убеждает только при большом отрыве, два — при обычном. В замере на 152 деталях с таким отрывом ошибок не было.
    sure = len(best) < 2 or bool(score[best[0]] - score[best[1]] >= (SURE if len(old["scores"]) > 1 else 0.1))
    return {"id": token, "box": part["box"], "width": w, "height": h, "frames": len(old["scores"]), "sure": sure, "variants": options}


def remember(token, img, box, square, tone, variants):
    (x, y, w, h), edge = box, max(box[2:]) // 8
    seen[token] = {"square": square, "lab": tone, "crop": img[max(y - edge, 0) : y + h + edge, max(x - edge, 0) : x + w + edge].copy(), "variants": variants}
    while len(seen) > 200:
        seen.popitem(last=False)


# ---------------------------------------------------------------- прошлые фото

KEEP_SHOTS = 100  # около 1,5 МБ каждое


def shot_file(shot, kind):
    return DATA / "shots" / f"{int(shot)}.{kind}"


def new_shot(con, jpeg):
    """Сначала сохраняем фото, потом разбираем: если разобрать не вышло, по снимку видно почему."""
    shot = time.time_ns() // 1_000_000
    shot_file(shot, "jpg").parent.mkdir(exist_ok=True)
    shot_file(shot, "jpg").write_bytes(jpeg)
    for old in sorted(int(f.stem) for f in (DATA / "shots").glob("*.jpg"))[:-KEEP_SHOTS]:
        shot_file(old, "jpg").unlink(missing_ok=True)
        shot_file(old, "json").unlink(missing_ok=True)
        con.execute("delete from shots where id = ?", (old,))
    con.commit()
    return read_shot(con, shot)


def read_shot(con, shot):
    """Разобранное фото и что с деталями уже сделали. Фото без разбора разбираем сейчас."""
    import cv2

    photo, notes = shot_file(shot, "jpg"), shot_file(shot, "json")
    if not photo.exists():
        raise Oops("Этого фото уже нет: хранятся только последние")
    if not notes.exists():
        answer = recognize(con, photo.read_bytes())
        looks = {p["id"]: {"square": base64.b64encode(cv2.imencode(".png", seen[p["id"]]["square"])[1]).decode(), "lab": [float(x) for x in seen[p["id"]]["lab"]]} for p in answer["parts"]}
        notes.write_text(json.dumps({"answer": answer, "looks": looks}, ensure_ascii=False), encoding="utf-8")
        save_state(con, {"id": shot, "parts": [{"id": p["id"], "unsure": p["unsure"]} for p in answer["parts"]]})
    answer = json.loads(notes.read_text(encoding="utf-8"))["answer"]
    cats = dict(con.execute("select part_num, part_cat_id from rb.parts where part_num in (select part_num from need)"))
    for v in (v for p in answer["parts"] for v in p["variants"] if v["part_num"] in cats):
        v["drawer"] = drawer_of(v["name"], cats[v["part_num"]])  # фото могли разобрать, когда отделения были другими
    state = con.execute("select state from shots where id = ?", (int(shot),)).fetchone()
    return {**answer, "id": int(shot), "state": json.loads(state[0]) if state else None}


def recall(shot):
    """После перезапуска программы возвращает в память детали с этого фото."""
    import cv2
    import numpy as np

    if not shot or not shot_file(shot, "json").exists():
        return
    notes = json.loads(shot_file(shot, "json").read_text(encoding="utf-8"))
    if all(p["id"] in seen for p in notes["answer"]["parts"]):
        return
    img = cv2.imdecode(np.frombuffer(shot_file(shot, "jpg").read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    for p in notes["answer"]["parts"]:
        look = notes["looks"][p["id"]]
        square = cv2.imdecode(np.frombuffer(base64.b64decode(look["square"]), np.uint8), cv2.IMREAD_GRAYSCALE)
        remember(p["id"], img, p["box"], square, np.float32(look["lab"]), p["variants"])


def save_state(con, state):
    """was — каким разбор видело это устройство. Если второе уже успело его изменить, не пишем поверх: детали посчитались бы дважды."""
    text = lambda x: json.dumps(x, ensure_ascii=False)
    was, shot = state.pop("was", None), int(state["id"])
    if not was:
        con.execute("insert or replace into shots values(?, ?)", (shot, text(state)))
    elif not con.execute("update shots set state = ? where id = ? and state = ?", (text(state), shot, text(was))).rowcount:
        raise Oops("Этот разбор только что изменили на другом устройстве. Сейчас покажу свежий")


def now(con, shot):
    """Последнее фото и что решено по фото shot (не сказано, по какому, — по последнему). Так телефон и компьютер видят одно и то же."""
    latest = con.execute("select max(id) from shots").fetchone()[0]
    row = con.execute("select state from shots where id = ?", (shot or latest,)).fetchone()
    return {"latest": latest, "state": row and json.loads(row[0])}


def list_shots(con):
    states = {r[0]: json.loads(r[1])["parts"] for r in con.execute("select id, state from shots")}
    out = []
    for shot in sorted((int(f.stem) for f in (DATA / "shots").glob("*.jpg")), reverse=True):
        parts = states.get(shot)
        out.append({"id": shot, "total": parts and len(parts), "done": sum(bool(p.get("done")) for p in parts or []), "unsure": sum(bool(p.get("unsure")) for p in parts or [])})
    return out


cut_lock = threading.Lock()


def set_picture(num):
    """Набор без фона для цветной карточки. Оригинал весит мегабайты, поэтому готовую картинку храним."""
    file = DATA / "sets" / f"{num}.webp"
    with cut_lock:  # по одной, чтобы не занять весь компьютер
        if not file.exists():
            con = db()
            row = con.execute("select img from sets where set_num = ?", (num,)).fetchone()
            con.close()
            if not row or not row[0]:
                return None
            import vision

            file.parent.mkdir(exist_ok=True)
            part = file.with_suffix(".part")
            part.write_bytes(vision.cut_out(fetch(row[0])))
            part.replace(file)
    return file.read_bytes()


def shot_picture(shot, small):
    if not small:
        return shot_file(shot, "jpg").read_bytes()
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(shot_file(shot, "jpg").read_bytes(), np.uint8), cv2.IMREAD_REDUCED_COLOR_4)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tobytes()


def learn(lessons):
    """Человек ответил, что это за деталь: запоминаем её вид на наших фото и доучиваемся. Отменил — забываем.
    Фото с ответом тоже храним: когда их наберётся много, на них можно дообучить и саму модель."""
    import cv2
    import numpy as np
    import vision

    lessons = [x for x in lessons if re.fullmatch("[0-9a-f]{12}", x[0])]  # номер приходит от телефона, а ниже по нему удаляем
    con = db()
    try:
        # Все кадры живой камеры про одну деталь — один урок
        views = {t: live[t]["views"] if t in live else [seen[t]] for t, _, _, keep in lessons if keep and t in seen}
        rows = [
            (part, token, np.concatenate([vision.turned(v["square"]) for v in views[token]]).astype("float16").tobytes(),
             color, np.mean([v["lab"] for v in views[token]], 0).astype("float32").tobytes())
            for token, part, color, _ in lessons
            if token in views
        ]  # fmt: skip
        with con:
            con.executemany("delete from shapes where source = ?", [(token,) for token, *_ in lessons])
            con.executemany("insert into shapes values(?, ?, ?, ?, ?)", rows)
        for token, _, _, keep in lessons:
            if token in views or not keep:
                for photo in (DATA / "photos").glob(f"{token}*.jpg"):
                    photo.unlink()
            for i, view in enumerate(views.get(token, [])):
                photo = DATA / "photos" / f"{token}{f'-{i}' if i else ''}.jpg"
                photo.parent.mkdir(exist_ok=True)
                photo.write_bytes(cv2.imencode(".jpg", view["crop"], [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes())
        load_gallery(con)
    except Exception:
        traceback.print_exc()
    finally:
        con.close()


teacher = ThreadPoolExecutor(1)  # уроки по одному и по порядку: «Отменить» не должно обогнать запоминание


# ---------------------------------------------------------------- помощь Claude

CLAUDE_TASK = """Ты сверяешь детали LEGO. Картинка разбита на полосы. В каждой слева большое фото одной детали, снятое на телефон,
справа пронумерованные варианты из каталога, под картинкой их названия. Для каждой полосы выбери вариант той же формы, размера и цвета.
Считай пупырышки, сравнивай пропорции. На фото деталь может лежать на боку или вверх дном. Если точно такой среди вариантов нет, ответь 0."""
CLAUDE_ANSWER = {
    "type": "object", "required": ["answers"], "additionalProperties": False,
    "properties": {"answers": {"type": "array", "items": {
        "type": "object", "required": ["row", "variant"], "additionalProperties": False,
        "properties": {"row": {"type": "integer"}, "variant": {"type": "integer"}}}}},
}  # fmt: skip


def paste(sheet, img, x, y, size):
    import cv2

    k = size / max(img.shape[:2])
    img = cv2.resize(img, (max(1, int(img.shape[1] * k)), max(1, int(img.shape[0] * k))), interpolation=cv2.INTER_AREA)
    y, x = y + (size - img.shape[0]) // 2, x + (size - img.shape[1]) // 2
    sheet[y : y + img.shape[0], x : x + img.shape[1]] = img


def ask_claude(tokens, options=20, per_sheet=6):
    """Показывает сомнительные детали программе Claude Code на этом компьютере. Уходят только вырезки деталей, не всё фото.
    Ответ: {деталь: место варианта в списке или None, если ни один не подошёл}."""
    import cv2
    import numpy as np

    asked = [(t, seen[t]) for t in tokens if t in seen]
    if not asked:
        raise Oops("Программу перезапускали. Сфотографируйте детали ещё раз")

    def picture(url):
        try:
            return cv2.imdecode(np.frombuffer(fetch(url), np.uint8), cv2.IMREAD_COLOR)
        except OSError:
            return None

    urls = {v["img"] for _, s in asked for v in s["variants"][:options] if v["img"]}
    with ThreadPoolExecutor(8) as pool:
        pics = dict(zip(urls, pool.map(picture, urls)))
    content = []
    for start in range(0, len(asked), per_sheet):
        group, names = asked[start : start + per_sheet], []
        sheet = np.full((244 * len(group), 1464, 3), 255, np.uint8)
        for r, (_, s) in enumerate(group):
            paste(sheet, s["crop"], 4, 244 * r + 4, 236)
            cv2.putText(sheet, f"#{start + r + 1}", (6, 244 * r + 28), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (200, 0, 0), 3, cv2.LINE_AA)
            for n, v in enumerate(s["variants"][:options]):
                x, y = 244 + 122 * (n % 10), 244 * r + 122 * (n // 10)
                if (pic := pics.get(v["img"])) is not None:
                    paste(sheet, pic, x + 3, y + 3, 116)
                cv2.putText(sheet, str(n + 1), (x + 3, y + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 220), 2, cv2.LINE_AA)
            names.append(f"Полоса {start + r + 1}: " + "; ".join(f"{n + 1}. {v['name']}, {v['color']}" for n, v in enumerate(s["variants"][:options])))
        jpeg = base64.b64encode(cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 90])[1]).decode()
        content += [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": jpeg}}, {"type": "text", "text": "\n".join(names)}]
    command = [
        # Имя «opus» в старых версиях программы ведёт на прошлую модель, а та ошибалась вдвое чаще.
        shutil.which("claude") or "claude", "-p", "--model", "claude-opus-5-6", "--fallback-model", "opus", "--safe-mode", "--tools", "", "--no-session-persistence",
        "--system-prompt", CLAUDE_TASK, "--json-schema", json.dumps(CLAUDE_ANSWER),
        "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
    ]  # fmt: skip
    try:
        message = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
        run = subprocess.run(command, input=message, capture_output=True, text=True, encoding="utf-8", timeout=180)
    except subprocess.TimeoutExpired:
        raise Oops("Claude слишком долго думает. Попробуйте ещё раз или выберите деталь сами") from None
    except OSError:
        raise Oops("На компьютере нет программы Claude Code") from None
    events = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    if result.get("is_error") or "structured_output" not in result:
        why = str(result.get("result") or run.stderr).strip()
        if re.search("oauth|authenticat|log ?in|logged", why, re.I):
            raise Oops("Claude на компьютере просит войти. Откройте там терминал и выполните: claude auth login")
        raise Oops(f"Claude не ответил: {why[:200] or 'причина неизвестна'}")
    out = {}
    for a in result["structured_output"]["answers"]:
        if 1 <= a["row"] <= len(asked):
            token, s = asked[a["row"] - 1]
            out[token] = a["variant"] - 1 if 1 <= a["variant"] <= min(options, len(s["variants"])) else None
    return out


# ---------------------------------------------------------------- HTTP


def api(method, path, query, body):
    con = db()
    try:
        with con:
            if method == "GET":
                if path == "/api/sets":
                    slots = cabinet(con)
                    return {"sets": list_sets(con), "progress": progress, "drawers": [{"name": d[0], "slot": slots.index(i)} for i, d in enumerate(DRAWERS)], "byset": by_set(con), "currency": currency(con), "rates": {y: {"€": e, "$": d, "₽": r} for y, (e, d, r) in RATES.items()}, "claude": bool(shutil.which("claude")), "secure": secure_port}
                if path == "/api/set":
                    return booklet_numbers(con, query["num"], set_parts(con, query["num"]))
                if path == "/api/shots":
                    return list_shots(con)
                if path == "/api/shot":
                    return read_shot(con, query["id"])
                if path == "/api/now":
                    return now(con, query.get("id"))
                if path == "/api/closet":
                    return closet(con)
                if path == "/api/number":
                    return by_number(con, query.get("n", ""))
                if path == "/api/search":
                    q = query["q"].strip()
                    like = f"%{q}%"
                    return dicts(
                        con.execute(
                            """select set_num, name, year, num_parts, img_url img from rb.sets where (set_num like ? or name like ?) and num_parts > 0
                            order by set_num like ? desc, year desc limit 30""",
                            (q + "%", like, q + "-%"),
                        )
                    )
            elif path == "/api/photo":
                return new_shot(con, body)
            elif path == "/api/live":
                return look(con, query.get("id"), body)
            else:
                data = json.loads(body)
                if path == "/api/sets":
                    out = add_sets(con, data["text"])
                    con.commit()
                    if out["added"]:
                        threading.Thread(target=index_shapes, daemon=True).start()
                    return out
                if path == "/api/status":
                    set_status(con, data["num"], data["status"])
                    return {}
                if path == "/api/money":
                    return set_money(con, data["num"], data["field"], data["value"])
                if path == "/api/currency":
                    if data["value"] not in CURRENCY:
                        raise Oops("Такой валюты нет")
                    con.execute("insert or replace into settings values('currency', ?)", (data["value"],))
                    return {}
                if path == "/api/remove":
                    con.execute("delete from need where set_num = ?", (data["num"],))
                    con.execute("delete from sets where set_num = ?", (data["num"],))
                    con.execute("delete from gone where set_num = ?", (data["num"],))
                    con.execute("delete from money where set_num = ?", (data["num"],))
                    return {}
                if path == "/api/shot":
                    save_state(con, data)
                    return {}
                if path == "/api/ask":
                    recall(data.get("shot"))
                    return ask_claude(data["ids"])
                if path == "/api/where":
                    return where(con, data["items"])
                if path == "/api/sorting":
                    con.execute(f"pragma user_version = {int(bool(data['byset']))}")
                    return {}
                if path == "/api/cabinet":
                    swap(con, data["a"], data["b"])
                    return {}
                if path == "/api/learn":
                    lesson = data["learn"], data["part_num"], data["color_id"], bool(data["keep"])
                    if not con.execute("select 1 from need where part_num = ? and color_id = ?", lesson[1:3]).fetchone():
                        raise Oops("Такой детали нет в ваших наборах")
                    teacher.submit(learn, [lesson]).result()
                    if lesson[3] != bool(con.execute("select 1 from shapes where source = ?", lesson[:1]).fetchone()):
                        raise Oops("Не получилось запомнить. Покажите деталь ещё раз")
                    return {}
                if path == "/api/put":
                    for it in data["items"]:
                        put(con, it["part_num"], it["color_id"], it["place"], it["n"])
                    if state := data.get("shot"):  # в той же записи, что и счёт: иначе детали можно посчитать дважды
                        save_state(con, state)
                    if lessons := [(it["learn"], it["part_num"], it["color_id"], it["n"] > 0) for it in data["items"] if it.get("learn")]:
                        recall(state and state["id"])
                        teacher.submit(learn, lessons)
                    return {}
        raise Oops("Такой страницы нет")
    finally:
        con.close()


DEV = bool(os.environ.get("LEGO_DEV"))  # запущены через start-dev.bat
STARTED = time.time_ns()
# Разбор сохранён и откроется снова. Ждём, только пока фото загружается, думает Claude или человек что-то выбирает.
DEV_SCRIPT = """<script>{
  let known
  setInterval(async () => {
    try {
      const now = await (await fetch('/dev')).json()
      if (known && now !== known) {
        const busy = cam || shot && (shot.asking || !shot.id && !shot.error) || document.querySelector('dialog[open]') || document.querySelector('#nums')?.value
        if (!busy) location.reload()
      } else known = now
    } catch {}  // сервер как раз перезапускается
  }, 2000)
}</script>"""


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, kind="application/json; charset=utf-8", cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        url = urlsplit(self.path)
        if self.command == "GET" and url.path == "/":
            page = (HERE / "index.html").read_bytes()
            return self.reply(200, page + DEV_SCRIPT.encode() if DEV else page, "text/html; charset=utf-8")
        if DEV and url.path == "/dev":
            return self.reply(200, json.dumps(f"{STARTED} {(HERE / 'index.html').stat().st_mtime_ns}").encode())
        if self.command == "GET" and (photo := re.fullmatch(r"/shots/(\d{1,15})\.jpg", url.path)) and shot_file(photo[1], "jpg").exists():
            return self.reply(200, shot_picture(photo[1], url.query == "small"), "image/jpeg")
        if self.command == "GET" and (num := re.fullmatch(r"/sets/([\w-]{1,30})\.webp", url.path, re.ASCII)):
            try:
                body = set_picture(num[1])
            except Exception:  # нет интернета или странная картинка: страница покажет оригинал
                traceback.print_exc()
                body = None
            return self.reply(200, body, "image/webp", "max-age=604800") if body else self.reply(404, b"")
        try:
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                raise Oops("Запрос с чужого сайта")
            size = int(self.headers.get("Content-Length") or 0)
            if size > 30_000_000:
                raise Oops("Слишком большой файл")
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            answer, code = api(self.command, url.path, query, self.rfile.read(size)), 200
        except Oops as e:
            answer, code = {"error": str(e)}, 400
        except Exception:
            traceback.print_exc()
            answer, code = {"error": "На компьютере что-то сломалось, подробности в чёрном окне программы"}, 500
        self.reply(code, json.dumps(answer, ensure_ascii=False).encode())

    do_GET = do_POST = handle_any

    def log_message(self, *args):
        pass


secure_port = 0  # станет SECURE_PORT, когда защищённый адрес заработает


class SecureServer(ThreadingHTTPServer):
    def finish_request(self, request, address):  # уже в своём потоке: медленный телефон не держит остальных
        request.settimeout(30)
        with self.lock.wrap_socket(request, server_side=True) as safe:
            super().finish_request(safe, address)

    def handle_error(self, request, address):
        if not isinstance(sys.exception(), OSError):  # телефон, который ещё не доверяет адресу, просто обрывает связь
            super().handle_error(request, address)


def certificate(address):
    """Домашний сертификат на адрес этого компьютера. Делает openssl, он ставится вместе с Git."""
    name = DATA / "https" / address
    cert, key = Path(f"{name}.pem"), Path(f"{name}.key")
    if not (cert.exists() and key.exists() and time.time() - cert.stat().st_mtime < 700 * 86400):
        git = shutil.which("git")
        tool = shutil.which("openssl") or next((str(p) for up in (Path(git).parents if git else []) if (p := up / "usr/bin/openssl.exe").exists()), None)
        if not tool:
            raise OSError("нет openssl, он ставится вместе с Git для Windows")
        cert.parent.mkdir(parents=True, exist_ok=True)
        where = "DNS:localhost" if address == "localhost" else f"IP:{address},DNS:localhost"
        subprocess.run([tool, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "800", "-subj", "/CN=Lego sorter", "-addext", f"subjectAltName={where}",
            "-addext", "extendedKeyUsage=serverAuth", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True, timeout=60)  # fmt: skip
    lock = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    lock.load_cert_chain(cert, key)
    return lock


def start_secure(address):
    global secure_port
    try:
        lock = certificate(address)
        SecureServer.allow_reuse_address = False
        server = SecureServer(("0.0.0.0", SECURE_PORT), Handler)
    except (OSError, subprocess.SubprocessError) as e:
        return print(f"  Живая камера на телефоне не заработает: {e}\n", flush=True)
    server.lock, secure_port = lock, SECURE_PORT
    threading.Thread(target=server.serve_forever, daemon=True).start()


def get_catalog():
    if CATALOG.exists():
        return
    print("Скачиваю каталог Лего (28 МБ)…", flush=True)
    DATA.mkdir(exist_ok=True)
    part = CATALOG.with_suffix(".part")
    with urllib.request.urlopen(CATALOG_URL, timeout=60) as src, lzma.open(src) as xz, open(part, "wb") as dst:
        shutil.copyfileobj(xz, dst, 1 << 20)
    part.replace(CATALOG)


def home_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:  # ничего не отправляет, только узнаёт свой адрес
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return "localhost"


def start():
    get_catalog()
    con = db()
    con.executescript(SCHEMA)
    have = {c["name"] for c in con.execute("pragma main.table_info(money)")}
    for name, kind in (("about", "int not null default 0"), ("sold_year", "int")):  # about: цену покупки прикинули по каталогу
        if name not in have:
            con.execute(f"alter table money add column {name} {kind}")
    con.close()


def warm_up():
    """Готовит эталоны и заранее загружает модель, иначе первое фото ждёт её лишние секунды."""
    index_shapes()
    import numpy as np
    import vision

    vision.find_parts(np.full((600, 800, 3), 255, np.uint8))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    start()
    ThreadingHTTPServer.allow_reuse_address = False  # иначе Windows разрешит вторую копию на том же адресе
    try:
        server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    except OSError:
        sys.exit(f"\n  Не могу занять порт {PORT}. Скорее всего, программа уже запущена в другом окне.\n")
    threading.Thread(target=warm_up, daemon=True).start()
    start_secure(home_address())
    print(f"\n  Откройте на телефоне (в той же сети Wi-Fi):  http://{home_address()}:{PORT}\n\n  Закрыть программу: закройте это окно.\n", flush=True)
    server.serve_forever()
