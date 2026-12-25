"""서울 25개 구 음식점·카페 인허가를 새로 받아 앱이 읽는 feed.json 을 만든다. 원본은 저장하지 않는다.

python refresh.py 결과.json [--prev 지난.json] [--raw 원본폴더]
받은 데이터가 이상하면 오류로 끝나고 결과 파일을 건드리지 않는다. 서울시 인증키는 환경변수 SEOUL_API_KEY 로 받는다.
"""
import argparse, collections, datetime as dt, difflib, gzip, json, os, pathlib, re, time
from concurrent.futures import ThreadPoolExecutor
import requests
from pyproj import Transformer
import prior

HERE = pathlib.Path(__file__).parent
WEEKS = 26
GUS = "JN JG YS SD GJ DD JR SB GB DB NW EP SM MP YC GS GR GC YD DJ GA SC GN SP GD".split()
CODES = {"072404": "일반음식점", "072405": "휴게음식점"}
FIELDS = "MGTNO BPLCNM APVPERMYMD DCBYMD SITEWHLADDR RDNWHLADDR UPTAENM FACILTOTSCP X Y UPDATEDT".split()
TYPE = {"기타": "음식점", "기타 휴게음식점": "카페·간식", "일반조리판매": "카페·간식", "커피숍": "카페"}
# 서울시 데이터 좌표계(EPSG:5174, 보정된 중부원점 TM)
TM = Transformer.from_crs(
    "+proj=tmerc +lat_0=38 +lon_0=127.0028902777778 +k=1 +x_0=200000 +y_0=500000 +ellps=bessel "
    "+units=m +towgs84=-115.80,474.99,674.11,1.16,-2.31,-1.63,6.43", "EPSG:4326", always_xy=True)


# ---------- 받기 ----------
def page(key, service, start):
    for attempt in range(5):
        try:
            url = f"http://openapi.seoul.go.kr:8088/{key}/json/{service}/{start}/{start + 999}/"
            return requests.get(url, timeout=60).json()[service]
        except Exception as e:  # 키가 담긴 주소는 출력하지 않음
            err = type(e).__name__
            time.sleep(3 * (attempt + 1))
    raise SystemExit(f"받기 실패: {service} {start} {err}")


def collect(key, gu, code):
    service, rows, passes, quiet = f"LOCALDATA_{code}_{gu}", {}, 0, 0
    while quiet < 3 and passes < 25:  # 호출마다 행 순서가 바뀌므로 다 모일 때까지 반복
        before, start, total = len(rows), 1, 1
        while start <= total:
            body = page(key, service, start)
            total = body["list_total_count"]
            for r in body["row"]:
                r = {k: str(r.get(k) or "").strip() for k in FIELDS}
                old = rows.get(r["MGTNO"])  # 원본에 같은 번호가 두 번 있기도 하다. 늘 최근 갱신분을 쓴다
                if not old or (r["UPDATEDT"], str(r)) > (old["UPDATEDT"], str(old)):
                    rows[r["MGTNO"]] = r
            start += 1000
        passes += 1
        quiet = quiet + 1 if len(rows) == before else 0
        if len(rows) >= total:
            break
    print(f"{gu} {code} {len(rows)}/{total} 반복 {passes}", flush=True)
    # 번호 중복 때문에 고유 개수가 전체보다 0.3%쯤 적은 구가 있다. 3번 연속 새 행이 없으면 다 받은 것
    if total < 100 or (len(rows) < total and quiet < 3) or len(rows) < total * 0.99:
        raise SystemExit(f"덜 받음: {service} {len(rows)}/{total}")
    return gu, code, list(rows.values())


def download():
    key = os.environ["SEOUL_API_KEY"].strip()
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(lambda j: collect(key, *j), [(g, c) for g in GUS for c in CODES]))


# ---------- 걸러내기 ----------
def day(s):
    return dt.date.fromisoformat(s[:10]) if s else None


def norm(name):
    return re.sub(r"[\W_]", "", re.sub(r"\(.*?\)", "", name)).lower()


def similar(a, b):
    a, b = norm(a), norm(b)
    if min(len(a), len(b)) < 2:
        return a == b
    return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


def reason(kind, r, at):
    """주민에게 쓸모없는 항목이면 사유, 아니면 빈 문자열."""
    if r["area"] == 0 or (r["close"] and (r["close"] - r["open"]).days <= 14):
        return "행사·한시 영업"
    if re.search(r"구내식당|급식|사원식당|직원식당", r["BPLCNM"] + r["UPTAENM"]):
        return "구내식당"
    if r["UPTAENM"] == "편의점" or re.search(r"지에스|GS ?25|씨유|CU\)|이마트24|세븐일레븐|PC", r["BPLCNM"]):
        return "편의점·PC방 부속"
    for o in at[r["jibun"]]:
        if o is r or not similar(o["BPLCNM"], r["BPLCNM"]):
            continue
        a, b = (o["close"], r["open"]) if kind == "신규" else (r["close"], o["open"])
        if a and b and abs((b - a).days) <= 60:
            return "명의·업종 변경"
    return ""


def parse(parts):
    rows = []
    for file, code, raw in parts:
        for r in raw:
            r = {k: str(r.get(k) or "").strip() for k in FIELDS}
            gu = re.search(r"\s(\S+구)\s", (r["SITEWHLADDR"] or r["RDNWHLADDR"]) + " ")
            j = re.search(r"구\s+(\S+?(?:동|가|로(?!동)))(?:\s|\d*동)?\s*(산?\s*\d+(?:-\d+)?)?", r["SITEWHLADDR"])
            road = re.search(r"구\s+(\S+(?:로|길))\s+(?:지하\s*)?(\d+)", r["RDNWHLADDR"])
            r.update(file=file, cat=CODES[code], own=gu and gu[1], dong=j and j[1], road=road and (road[1], int(road[2])),
                     jibun=(gu and gu[1], j[1], j[2]) if j and j[2] else None,
                     open=day(r["APVPERMYMD"]), close=day(r["DCBYMD"]), area=float(r["FACILTOTSCP"] or -1), pos=None)
            if r["X"]:
                lon, lat = TM.transform(float(r["X"]), float(r["Y"]))
                r["pos"] = (lat, lon)
            rows.append(r)
    rows.sort(key=lambda r: (r["cat"], r["MGTNO"]))  # 받은 순서가 날마다 달라도 같은 결과가 나오도록
    names = collections.defaultdict(collections.Counter)
    for r in rows:
        names[r["file"]][r["own"]] += 1
    pos, by_road = {}, collections.defaultdict(list)
    for r in rows:
        r["gu"] = names[r["file"]].most_common(1)[0][0]
        if r["pos"]:
            if r["road"]:
                by_road[r["gu"], r["road"][0]].append((r["road"][1], r["pos"]))
            if r["jibun"]:
                pos.setdefault(r["jibun"], r["pos"])
    for r in rows:  # 좌표가 없으면 같은 지번, 다음은 같은 도로의 가까운 건물번호
        r["pos"] = r["pos"] or pos.get(r["jibun"])
        near = r["road"] and by_road.get((r["gu"], r["road"][0]))
        if not r["pos"] and near:
            n, p = min(near, key=lambda x: abs(x[0] - r["road"][1]))
            if abs(n - r["road"][1]) <= 20:
                r["pos"] = p
    return rows


def build(rows):
    as_of = max(r["UPDATEDT"] for r in rows)[:10]
    end = day(as_of)
    start = end - dt.timedelta(days=7 * WEEKS - 1)
    at = collections.defaultdict(list)
    for r in rows:
        if r["jibun"] and r["area"] != 0:
            at[r["jibun"]].append(r)
    per_day = collections.Counter((r["gu"], r["close"]) for r in rows if r["close"])
    events, seen = [], set()
    for r in rows:
        for kind, d in (("신규", r["open"]), ("폐업", r["close"])):
            if not d or not start <= d <= end or reason(kind, r, at):
                continue
            key = (kind, r["gu"], r["jibun"], norm(r["BPLCNM"]), d)
            if key not in seen:
                seen.add(key)
                events.append((kind, r))
    before = prior.find(rows, [r for kind, r in events if kind == "신규"], lambda k, r: reason(k, r, at), similar, per_day)
    shops = {}
    for kind, r in events:
        if not r["pos"]:
            continue
        s = shops.setdefault(r["MGTNO"], {
            "id": r["MGTNO"], "n": r["BPLCNM"], "k": "f" if r["cat"] == "일반음식점" else "c",
            "t": TYPE.get(r["UPTAENM"], r["UPTAENM"]).split("(")[0], "g": r["gu"],
            "a": re.sub(r"^서울특별시\s*", "", r["RDNWHLADDR"] or r["SITEWHLADDR"]),
            "y": round(r["pos"][0], 5), "x": round(r["pos"][1], 5)})
        if kind == "신규":
            s["o"] = str(r["open"])
            if r["MGTNO"] in before:
                s["p"] = before[r["MGTNO"]]["BPLCNM"]  # 같은 층·호에 있던 가게
        elif per_day[r["gu"], r["close"]] >= 20:
            s["b"] = 1  # 몰아서 입력된 폐업. 목록에는 안 나오고 관심 목록의 상태에만 쓴다
        else:
            s["c"] = str(r["close"])
    stations = json.loads((HERE / "stations.json").read_text(encoding="utf-8"))
    return {"asOf": as_of, "shops": list(shops.values()), "stations": stations}


# ---------- 점검 ----------
def check(feed, body, prev, today):
    """하나라도 어긋나면 그날은 새 파일을 내보내지 않는다."""
    shops, new, closed = feed["shops"], sum("o" in s for s in feed["shops"]), sum("c" in s for s in feed["shops"])
    size = len(gzip.compress(body)) // 1024
    print(f"기준일 {feed['asOf']}, 가게 {len(shops)}, 신규 {new}, 폐업 {closed}, 이전 가게 {sum('p' in s for s in shops)}, 압축 {size}KB")
    problems = []
    if set().union(*shops) - set("id n k t g a y x o c b p".split()):
        problems.append("허용하지 않은 항목")
    if not all(37.4 < s["y"] < 37.72 and 126.7 < s["x"] < 127.2 for s in shops):
        problems.append("서울 밖 좌표")
    if any(len(v) > 200 or re.search(r"[\x00-\x1f<>]", v) for s in shops for v in s.values() if isinstance(v, str)):
        problems.append("이상한 글자")
    if len({s["g"] for s in shops}) != 25:
        problems.append("빠진 구")
    if not dt.timedelta(0) <= today - day(feed["asOf"]) <= dt.timedelta(days=7):
        problems.append("기준일이 일주일 넘게 지났거나 미래")
    if size > 700:
        problems.append("파일이 너무 큼")
    if prev:
        old = sum("o" in s for s in prev["shops"]), sum("c" in s for s in prev["shops"])
        if any(abs(a - b) > b * 0.15 for a, b in zip((new, closed), old)):
            problems.append(f"지난번과 15% 넘게 다름 {old} → {(new, closed)}")
        if feed["asOf"] < prev["asOf"]:
            problems.append("기준일이 지난번보다 앞섬")
    return problems


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=pathlib.Path)
    ap.add_argument("--prev", type=pathlib.Path)
    ap.add_argument("--raw", type=pathlib.Path)
    args = ap.parse_args()
    if args.raw:
        parts = [(*f.stem.split("_"), json.loads(f.read_text(encoding="utf-8"))) for f in sorted(args.raw.glob("*.json"))]
    else:
        parts = download()
    feed = build(parse(parts))
    body = json.dumps(feed, ensure_ascii=False, separators=(",", ":")).encode()
    prev = json.loads(args.prev.read_text(encoding="utf-8")) if args.prev else None
    if problems := check(feed, body, prev, dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()):
        raise SystemExit("내보내지 않음: " + ", ".join(problems))
    tmp = args.out.with_suffix(".tmp")
    tmp.write_bytes(body)
    tmp.replace(args.out)
    print("저장", args.out)
