"""Самопроверка: python test_server.py. Маленький каталог во временной папке, настоящие данные не трогает."""
import json
import sqlite3
import tempfile
import time
import types
from pathlib import Path

import cv2
import numpy as np

import server
import vision

tmp = Path(tempfile.mkdtemp())
server.DATA, server.CATALOG, server.MINE = tmp, tmp / "rb.db", tmp / "my.db"
c = sqlite3.connect(server.CATALOG)
c.executescript("""
create table sets(set_num, name, year, num_parts, img_url, theme_id); create table themes(id, name, parent_id);
insert into themes values(1,'Technic',null),(2,'City',null),(3,'Police',2),(4,'Seasonal',null),(5,'Advent',4),(6,'City',5),(7,'Despicable Me 4',null); create table inventories(id, version, set_num);
create table inventory_parts(inventory_id, part_num, color_id, quantity, is_spare, img_url);
create table inventory_minifigs(inventory_id, fig_num, quantity); create table inventory_sets(inventory_id, set_num, quantity);
create table parts(part_num, name, part_cat_id); create table colors(id, name, rgb, is_trans);
create table part_rels_resolved(rel_type, child_part_num, parent_part_num);
create table elements(element_id integer primary key, part_num text, color_id integer, design_id integer);
insert into elements values(300121,'3001',4,3001),(302323,'3023',1,3023),(6225,'3023',1,28653),(900000,'3001',4,null);
insert into sets values('100-1','Маленький',2020,3,null,3),('200-1','Большой',2021,12,null,1),('300-1','Комплект',2022,0,null,null),('400-1','Без деталей',2022,0,null,6);
insert into inventories values(1,1,'100-1'),(2,1,'200-1'),(3,1,'300-1'),(4,2,'100-1'),(9,1,'fig-1');
insert into inventory_sets values(3,'100-1',1),(3,'200-1',1);
insert into inventory_parts values(1,'3001',4,2,0,'u1'),(1,'3001',4,5,1,'u1'),(4,'3001',4,99,0,'u1'),
 (2,'3001b',4,3,0,'u2'),(2,'3023',1,9,0,'u3'),(9,'973',0,1,0,'u4');
insert into inventory_minifigs values(1,'fig-1',2);
insert into parts values('3001','Brick 2 x 4',11),('3001b','Brick 2 x 4 old',11),('3023','Plate 1 x 2',14),('973','Torso',60),
 ('3069b','Tile',15),('3069bpr0198','Tile with Print',15);
insert into colors values(4,'Red','C91A09',0),(1,'Blue','0055BF',0),(0,'Black','05131D',0);
insert into part_rels_resolved values('M','3001b','3001');
""")
c.commit()
c.close()
server.start()
con = server.db()

# номера достаём из любого текста; комплект раскладывается на свои наборы; повтор и неизвестный номер видны
r = server.add_sets(con, "наборы: 300, 999 и 100-1; телефон 12345678")
assert r == {"added": ["100-1", "200-1"], "known": [], "missing": ["999"]} or r["added"] == ["100-1", "200-1"] and r["missing"] == ["999"], r
assert server.add_sets(con, "100")["known"] == ["100"]
assert server.add_sets(con, "Police Car#999\n100 PiecesDate registered: 17 May 2025") == {"added": [], "known": [], "missing": ["999"]}

# запасные детали и вторая версия списка не считаются, человечки считаются, старая отливка — та же деталь
sets = {s["set_num"]: s for s in server.list_sets(con)}
assert (sets["100-1"]["total"], sets["200-1"]["total"]) == (2 + 2, 3 + 9), sets
brick = {"part_num": "3001", "color_id": 4}

# шесть одинаковых кирпичей на одном фото: 2 в маленький (ему осталось меньше), 3 в большой, лишний — в шкаф
first = [p[0]["set_num"] if p else "closet" for p in server.where(con, [brick] * 6)]
assert first == ["100-1"] * 2 + ["200-1"] * 3 + ["closet"], first
# если человек выбрал другой набор, остальные ответы это учитывают
assert server.where(con, [brick | {"set_num": "200-1"}, brick])[1][0]["left_"] == 2

# деталь находится по номеру с неё самой, по номеру из инструкции, по номеру старой и новой отливки
numbers = ["3001", "300121", "3001b", "30", "", "28653", "№ 3023", "999"]
assert [[v["part_num"] for v in server.by_number(con, n)] for n in numbers] == [["3001"], ["3001"], ["3001"], [], [], ["3023"], ["3023"], []]

server.put(con, "3001", 4, "100-1", 2)
try:
    server.put(con, "3001", 4, "100-1", 1)
    raise AssertionError("переполнили набор")
except server.Oops:
    pass
server.put(con, "3001", 4, "100-1", -1)
assert {p["part_num"]: p["have"] for p in server.set_parts(con, "100-1")} == {"3001": 1, "973": 0}
# номер из книжки: последний, который был к году набора, а без номеров пусто
server.tops[2020] = 400000  # номер 900000 выпустили позже
got = {p["part_num"]: p["element"] for p in server.booklet_numbers(con, "100-1", server.set_parts(con, "100-1"))}
assert got == {"3001": 300121, "973": None}, got
# показываем номер LEGO: у новой отливки свой, у детали с рисунком обычный номер формы
shown = [("3023", "x/elements/6225.jpg"), ("3069bpr0198", "x/elements/6225.jpg"), ("3069b", None), ("973", "u4")]
con.executemany("insert into closet values(?, 1, 1, ?)", shown)
numbers = server.describe(con, con.execute("select * from closet order by rowid"))
assert [r["number"] for r in numbers] == ["28653", "3069", "3069", "973"], numbers
con.execute("delete from closet")

# собранному и ненужному набору детали не предлагаем; детали ненужного ждём в своём ящике
con.execute("update sets set status = 'built' where set_num = '100-1'")
con.execute("update sets set status = 'skip' where set_num = '200-1'")
assert server.where(con, [brick]) == [[]]
server.put(con, "3001", 4, "closet", 1)
shelf = server.closet(con)
assert [i["qty"] for i in shelf[0]["items"]] == [1] and (shelf[0]["expected"], shelf[1]["expected"]) == (3, 9), shelf[:2]
try:
    server.put(con, "3001", 4, "closet", -2)
    raise AssertionError("в шкафу стало меньше нуля")
except server.Oops:
    pass

# «Был у нас»: набор в списке, его деталей не ищем, не ждём и не предлагаем; передумали — всё как было
def status(num="100-1"):
    return next(s["status"] for s in server.list_sets(con) if s["set_num"] == num)


con.execute("savepoint was")
for s in server.list_sets(con):
    server.set_status(con, s["set_num"], "need")
torso = lambda: "973" in {r["part_num"] for r in server.ours(con)}
have = [tuple(r) for r in con.execute("select * from need order by 1, 2, 3")]
assert status() == "need" and torso()
server.set_status(con, "100-1", "gone")
assert status() == "gone" and not torso()
assert not server.where(con, [{"part_num": "973", "color_id": 0}])[0]
server.set_status(con, "100-1", "need")
assert status() == "need" and torso() and have == [tuple(r) for r in con.execute("select * from need order by 1, 2, 3")]
# деньги: копейки не теряются, пусто — «не знаем», ноль — «отдали бесплатно», ерунду не записываем
cents = [server.set_money(con, "100-1", "paid", t)["paid"] for t in ("199,99", "1 234.5", "0", "", "80")]
assert cents == [19999, 123450, 0, None, 8000], cents
con.execute("update money set about = 1")
assert server.set_money(con, "100-1", "sold", "0") == {"paid": 8000, "sold": 0, "about": 1, "sold_year": server.time.localtime().tm_year}
con.execute("update money set sold_year = 2020")
assert server.set_money(con, "100-1", "sold", "25")["sold_year"] == 2020, "поправили сумму, год продажи прежний"
assert server.set_money(con, "100-1", "sold", "")["sold_year"] is None
server.set_money(con, "100-1", "sold", "0")
assert server.set_money(con, "100-1", "paid", "80")["about"] == 0, "вписали свою цену, она уже не примерная"
for bad in ("-5", "12,345", "дорого", "99999999"):
    try:
        server.set_money(con, "100-1", "paid", bad)
        raise AssertionError(f"записали {bad}")
    except server.Oops:
        pass
assert [(s["paid"], s["sold"]) for s in server.list_sets(con) if s["set_num"] == "100-1"] == [(8000, 0)]
con.execute("rollback to was")
# серия — верхний раздел каталога, календари не теряются в «сезонных»
themes = {i: (name, up) for i, name, up in con.execute("select id, name, parent_id from rb.themes")}
assert [server.series(themes, t) for t in (1, 3, 6, 7, None)] == ["Technic", "City", "City", "Minions", ""]
# мелочь в лотки, большое отдельно, остальное по видам
spots = {("Technic Axle 5", 46): "Оси на 4–6", ("Technic Axle 3 with Stop", 46): "Оси на 3", ("Technic Axle 2 Notched", 46): "Оси на 2", ("Technic Axle 10", 46): "Длинные балки и оси",
    ("Technic Pin 1/2 with Friction", 53): "Половинки штифтов", ("Technic Pin with Friction Ridges", 53): "Короткие штифты", ("Technic Axle Pin 3L with Friction", 53): "Длинные штифты",
    ("Technic Pin with Friction Ridges Lengthwise and Towball", 53): "Длинные штифты", ("Technic Axle Pin with Friction", 53): "Штифты с осью", ("Technic Pin Connector Hub with 1 Axle", 12): "Соединители",
    ("Technic Beam 1 x 5 Thick", 51): "Балки до 5 дырок", ("Technic Beam 1 x 7 Thick", 51): "Балки на 6–8 дырок", ("Technic Beam 1 x 15 Thick", 51): "Длинные балки и оси",
    ("Tyre 15 x 6 Offset Tread", 29): "Маленькие колёса", ("Wheel 30.4 x 20", 29): "Колёса и шины", ("Wheel Arch, Mudguard 4 x 2 1/2 x 2", 36): "Машины", ("Boat Hull 20 x 50 x 7", 35): "Большие объёмные",
    ("Plate 1 x 1", 14): "Пластины 1×1", ("Plate 1 x 6", 14): "Узкие пластины", ("Plate 1 x 8", 14): "Большие плоские", ("Plate 4 x 4", 14): "Широкие пластины", ("Plate 4 x 6", 14): "Большие плоские",
    ("Tile Round 1 x 1 with Cookie Print", 67): "Круглые плитки 1×1", ("Tile Round 1 x 1 Quarter", 67): "Плитки 1×1", ("Brick Sloped 30° 1 x 1 x 2/3 (Cheese Slope)", 3): "Маленькие скосы 1×1",
    ("Brick Sloped 75° 1 x 1 x 3", 3): "Прямые скосы", ("Bracket 1 x 1 - 1 x 2", 9): "Пластины 1×1 с секретом", ("Brick 1 x 1 x 3", 11): "Кирпичики", ("Brick 2 x 8", 11): "Большие объёмные",
    ("Plate Round Corner 2 x 2 with 1 x 1 Cutout", 21): "Круглые и конусы", ("Equipment Cup / Mug", 27): "Человечки и их вещи", ("Нечто новое", 999): "Звери и остальное"}  # fmt: skip
assert {k: server.DRAWERS[server.drawer_of(*k)][0] for k in spots} == spots
assert sorted(server.CABINET) == [-1, *range(len(server.DRAWERS))]
con.close()

# лист в неровном свете на полосатом столе, сеть ошиблась и приняла за деталь весь лист.
# Большую серую деталь с мягкой тенью, красную и кольцо видно и без сети, а стол, тень и дырка в кольце — не детали
y, x = np.mgrid[:600, :800]
photo = np.clip(np.array([110, 160, 200]) + 40 * (np.sin(y / 3) + np.sin(y / 7 + x / 90))[..., None], 0, 255)
shade = np.zeros((600, 800))
shade[145:320, 110:320] = 0.2
light = (240 - 60 * x / 800) * (1 - vision.cv2.GaussianBlur(shade, (0, 0), 12))
photo[50:550, 60:740] = light[50:550, 60:740, None]
photo[130:300, 100:300], photo[130:230, 450:600] = 150, (30, 30, 200)
vision.cv2.circle(photo, (430, 430), 50, (160, 60, 20), 12)
vision._cutout = lambda img: np.ones(img.shape[:2], np.uint8)
found = vision.find_parts(photo.astype(np.uint8))
assert np.abs(np.array([p["box"] for p in found]) - [[100, 130, 200, 170], [450, 130, 150, 100], [374, 374, 113, 113]]).max() < 8, [p["box"] for p in found]
assert found[2]["square"][100:124, 100:124].min() > 250 > found[0]["square"][100:124, 100:124].max()
# у мелкой детали тень почти такая же большая, как она сама, и в вырезку попадать не должна
tiny = np.full((3000, 2250, 3), 200.0)
shade = np.zeros((3000, 2250))
shade[1000:1150, 1000:1080] = 0.3
tiny *= 1 - vision.cv2.GaussianBlur(shade, (0, 0), 9)[..., None]
tiny[1000:1080, 1000:1080] = 40
vision._cutout = lambda img: np.zeros(img.shape[:2], np.uint8)
assert [p["box"][3] < 100 for p in vision.find_parts(tiny.astype(np.uint8))] == [True]
# без листа верим сети: кусочек внутри контура большой детали не считается второй деталью, а соседняя деталь считается
pieces = np.zeros((600, 800), np.uint8)
pieces[100:300, 100:300], pieces[130:300, 130:270], pieces[190:230, 180:220], pieces[400:500, 500:600] = 1, 0, 1, 1
vision._cutout = lambda img: pieces
assert [p["box"] for p in vision.find_parts(np.full((600, 800, 3), (60, 120, 180), np.uint8))] == [[100, 100, 200, 200], [500, 400, 100, 100]]

# пластина 4×4 чуть больше похожа на первую деталь, но по соседям видно, что она вдвое короче
sizes = [server.seen_size(n) for n in ("Brick 2 x 8", "Plate 4 x 4", "Brick 1 x 2", "Brick Curved 2 x 2 x 2/3", "Wheel 21 x 12")]
assert np.allclose(sizes[3], (2, 8**0.5)) and np.isnan(sizes[4]).all()
likeness = np.array([[0.60, 0.62, 0.1, 0.1, 0.1], [0.1, 0.9, 0.1, 0.1, 0.1], [0.1, 0.1, 0.9, 0.1, 0.1]])
assert vision.same_scale(likeness, [400, 250, 110], sizes).argmax(1).tolist() == [0, 1, 2]

# доучивание: каждое фото сдвинуто помехами, общими для всех деталей. По ответам про 12 деталей лучше узнаются остальные 48
rnd = np.random.default_rng(1)
unit = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
looks, noise = rnd.normal(size=(60, 768)), 4 * rnd.normal(size=(6, 768))
shots = [unit(looks[i] + rnd.normal(size=(8, 6)) @ noise).astype(np.float32) for i in range(60)]
con = server.db()
red = np.float32([40, 50, 40])
for i in range(60):
    con.execute("insert into need values('900-1', ?, 4, 1, 0, null)", (f"p{i}",))
    con.execute("insert into shapes values(?, 'catalog', ?, 4, ?)", (f"p{i}", unit(looks[[i] * 8]).astype(np.float16).tobytes(), red.tobytes()))
con.commit()
rb = sqlite3.connect(server.CATALOG)
rb.executemany("insert into parts values(?, 'Brick', 11)", [(f"p{i}",) for i in range(60)])
rb.commit()
rb.close()
vision.fingerprints, vision.turned = np.stack, lambda square: square


def guess(ids):
    vision.find_parts = lambda img: [{"box": [0, 0, 9, 9], "length": 9, "square": shots[i][0], "lab": red - 15} for i in ids]
    return server.recognize(con, vision.cv2.imencode(".png", pieces)[1].tobytes())["parts"]


def right(ids):
    return sum(p["variants"][0]["part_num"] == f"p{i}" for i, p in zip(ids, guess(ids)))


server.load_gallery(con)
before = right(range(12, 60))
told = [(p["id"], f"p{i}", 4, True) for i, p in enumerate(guess(range(12)))]
for i, (token, *_) in enumerate(told):
    server.seen[token]["square"] = shots[i]
server.learn(told)
assert before < 36 and right(range(12, 60)) > 45, (before, right(range(12, 60)))
assert np.abs(server.gallery[4](shots[0], np.float32([red - 15]))[1] - red).max() < 5  # и цвет поправлен на наш свет
assert {p.stem for p in (tmp / "photos").iterdir()} == {t[0] for t in told}  # фото с ответами остались для будущего обучения
server.learn([(*t[:3], False) for t in told] + [("catalog", "p0", 4, False), ("../my", "p0", 4, False)])
assert right(range(12, 60)) == before and not [*(tmp / "photos").iterdir()]  # «Отменить» стирает уроки и фото, но не каталог
con.close()

# Claude: ответы раскладываются по деталям, «нет такой» и лишние номера не ломают, просьбу войти видит человек
# прошлые фото: разбор переживает перезапуск, счёт и отметка «на месте» пишутся вместе, лишние фото удаляются
real, server.recognize = server.recognize, lambda con, jpeg: (server.remember("a" * 12, photo.astype(np.uint8), [100, 130, 200, 170], found[0]["square"], red, []),
    {"width": 800, "height": 600, "parts": [{"id": "a" * 12, "box": [100, 130, 200, 170], "unsure": True, "variants": []}]})[1]  # fmt: skip
jpeg = vision.cv2.imencode(".jpg", photo.astype(np.uint8))[1].tobytes()
shot = server.api("POST", "/api/photo", {}, jpeg)["id"]
before = server.seen.pop("a" * 12)
server.recall(shot)
after = server.seen.pop("a" * 12)
assert (before["square"] == after["square"]).all() and before["crop"].shape == after["crop"].shape
bad = {"items": [{"part_num": "3001", "color_id": 4, "place": "closet", "n": -99}], "shot": {"id": shot, "parts": [{"id": "a" * 12, "done": "1"}]}}
try:
    server.api("POST", "/api/put", {}, json.dumps(bad).encode())
    raise AssertionError("в шкафу стало меньше нуля")
except server.Oops:
    assert server.api("GET", "/api/shots", {}, b"")[0]["done"] == 0
server.api("POST", "/api/shot", {}, json.dumps(bad["shot"]).encode())
assert server.api("GET", "/api/shot", {"id": str(shot)}, b"")["state"]["parts"][0]["done"] == "1"
# телефон и компьютер: «Положили» на обоих сразу считается один раз
seen_by_both = server.api("GET", "/api/now", {"id": str(shot)}, b"")["state"]
tap = {"items": [{"part_num": "3001", "color_id": 4, "place": "closet", "n": 1}], "shot": {"id": shot, "parts": [{"id": "a" * 12, "done": "2"}], "was": seen_by_both}}
stock = lambda: sum(p["qty"] for d in server.api("GET", "/api/closet", {}, b"") for p in d["items"])
had = stock()
server.api("POST", "/api/put", {}, json.dumps(tap).encode())
try:
    server.api("POST", "/api/put", {}, json.dumps(tap).encode())
    raise AssertionError("деталь посчитали дважды")
except server.Oops:
    assert stock() == had + 1
# сначала раскладываем по видам, выбор общий для телефона и компьютера
assert not server.api("GET", "/api/sets", {}, b"")["byset"]
server.api("POST", "/api/sorting", {}, b'{"byset": true}')
assert server.api("GET", "/api/sets", {}, b"")["byset"]
# шкаф: у каждого вида деталей своё отделение, перестановка сохраняется, номер вне шкафа не портит порядок
where_is = lambda: [d["slot"] for d in server.api("GET", "/api/closet", {}, b"")]
old = where_is()
assert len(set(old)) == len(server.DRAWERS)
server.api("POST", "/api/cabinet", {}, json.dumps({"a": old[0], "b": old[1]}).encode())
assert where_is() == [old[1], old[0], *old[2:]]
try:
    server.api("POST", "/api/cabinet", {}, json.dumps({"a": old[0], "b": 99}).encode())
    raise AssertionError("отделения 99 нет")
except server.Oops:
    pass
server.KEEP_SHOTS = 1
time.sleep(0.01)
newer = server.api("POST", "/api/photo", {}, jpeg)["id"]
assert [s["id"] for s in server.api("GET", "/api/shots", {}, b"")] == [newer] and len(list((tmp / "shots").iterdir())) == 2
server.recognize = real

# живая камера: оценки кадров складываются, деталь не в середине не считается, другой цвет — уже другая деталь
kept = server.find, server.rate, server.describe
view = {"box": [300, 200, 200, 200], "square": found[0]["square"], "lab": np.float32([50, 0, 0])}
votes = iter([[0.5, 0.58, 0.1], [0.6, 0.5, 0.1], [0.9, 0.5, 0.1], [0.1, 0.2, 0.9]])
server.find = lambda jpeg: (photo.astype(np.uint8), [view])
server.rate = lambda con, parts: ([0, 1, 2], np.array([next(votes)]))
server.describe = lambda con, rows: rows
a = server.look(con, None, b"")
b = server.look(con, a["id"], b"")
c = server.look(con, a["id"], b"")
assert (a["variants"][0], b["variants"][0], a["sure"], b["sure"], c["sure"], c["frames"]) == (1, 0, False, False, True, 3) and c["id"] == a["id"]
view["lab"] = np.float32([50, 60, 0])
d = server.look(con, a["id"], b"")
assert d["id"] != a["id"] and d["frames"] == 1 and d["variants"][0] == 2 and d["sure"]  # большой отрыв виден с первого кадра
view["box"] = [0, 0, 50, 50]
assert server.look(con, d["id"], b"") == {"box": None}
server.find, server.rate, server.describe = kept
# «Запомнить»: все кадры детали становятся одним уроком и одинаково стираются
con = server.db()
for i, shown in enumerate(server.live[a["id"]]["views"]):
    shown["square"] = shots[i]
lesson = {"learn": a["id"], "part_num": "p0", "color_id": 4}
rows = lambda: [len(r[0]) for r in con.execute("select vec from shapes where source = ?", (a["id"],))]
server.api("POST", "/api/learn", {}, json.dumps(lesson | {"keep": True}).encode())
assert rows() == [3 * 8 * 768 * 2] and len([*(tmp / "photos").iterdir()]) == 3
server.api("POST", "/api/learn", {}, json.dumps(lesson | {"keep": False}).encode())
assert not rows() and not [*(tmp / "photos").iterdir()]
for bad in ({"part_num": "нет такой"}, {"learn": "0" * 12}):
    try:
        server.api("POST", "/api/learn", {}, json.dumps(lesson | {"keep": True} | bad).encode())
        raise AssertionError("запомнили то, чего нет")
    except server.Oops:
        pass
con.close()

server.seen.update({t: {"crop": photo.astype(np.uint8), "variants": [{"img": None, "name": "Brick", "color": "красный"}] * 3} for t in "abcdefg"})


def claude_says(**reply):
    lines = json.dumps({"type": "system"}) + "\n" + json.dumps({"type": "result"} | reply)
    server.subprocess.run = lambda *a, **k: types.SimpleNamespace(stdout=lines, stderr="")


picks = [(1, 3), (2, 0), (7, 9), (50, 1)]
claude_says(is_error=False, structured_output={"answers": [{"row": r, "variant": v} for r, v in picks]})
assert server.ask_claude("abcdefg") == {"a": 2, "b": None, "g": None}
claude_says(is_error=True, result="Failed to authenticate: OAuth session expired")
try:
    server.ask_claude("a")
    raise AssertionError("ошибка входа потерялась")
except server.Oops as e:
    assert "claude auth login" in str(e)
# набор вырезан и из белого, и из чёрного фона
for back, thing in ((255, (40, 40, 200)), (0, (90, 90, 90))):
    page = np.full((80, 120, 3), back, np.uint8)
    page[20:60, 30:90] = thing
    page[35:45, 50:70] = back
    cut = cv2.imdecode(np.frombuffer(vision.cut_out(cv2.imencode(".png", page)[1].tobytes()), np.uint8), cv2.IMREAD_UNCHANGED)
    h, w = cut.shape[:2]
    assert 36 <= h <= 42 and 56 <= w <= 62 and cut[8, 8, 3] == 255, cut.shape
    assert (cut[h // 2, w // 2, 3] == 0) == (back == 255)  # просвет ищем только на белом
print("всё в порядке")
