"""새로 허가받은 가게와 같은 자리(건물·동·층·호)에 바로 전에 있던 가게를 찾는다. 애매하면 찾지 않은 것으로 한다."""
import collections, re

NUM = r"[가-힣A-Za-z]*\d+(?:-\d+)?"


def spot(r):
    """(건물, 동, 층), 호. 층도 호도 없거나 '일부'처럼 자리를 알 수 없으면 None."""
    m = re.search(r"구\s+(\S+(?:로|길)\s+(?:지하\s*)?\d+(?:-\d+)?)(?![\d-])(.*)", r["RDNWHLADDR"])
    if not m:
        return None
    s = m[2].upper()
    if re.search(r"일부|앞|광장|옥외|한시|행사", s):
        return None
    s = re.sub(r"제\s*(?=\d)|지상\s*", "", s)
    s = re.sub(r"(?:지하|지|B|비)\s*(\d+)\s*층", r"B\1층", s)
    floors = set()
    for f in re.findall(r"((?:B?\d+\s*층?\s*[,~]\s*)*B?\d+)\s*층", s):
        floors.add(re.sub(r"[\s층]", "", f))
    if re.search(r"지층|지하층", s):
        floors.add("지층")
    s = re.sub(r"(?:B?\d+\s*층?\s*[,~]\s*)*B?\d+\s*층", " ", s)
    units = {re.sub(r"[\s호]", "", u) for u in re.findall(rf"((?:{NUM}\s*호?\s*[,~]\s*)*{NUM})\s*호", s)}
    units |= set(re.findall(r"좌측|우측|중앙|가운데|왼쪽|오른쪽|전면|후면|안쪽", s))
    dongs = {d for d in re.findall(r"[A-Z0-9가-힣]+동(?![가-힣])", s) if d != (r["dong"] or "").upper()}
    if not floors and not units:
        return None
    return (r["gu"], re.sub(r"\s", "", m[1]), frozenset(dongs), frozenset(floors)), frozenset(units)


def find(rows, new, reason, similar, per_day):
    """새 가게 MGTNO → 이전 가게 행"""
    place, floor = {}, collections.defaultdict(list)
    for r in rows:
        if p := spot(r):
            place[r["MGTNO"]] = p
            floor[p[0]].append(r)
    found = {}
    for r in new:
        if r["MGTNO"] not in place:
            continue
        key, units = place[r["MGTNO"]]
        others = [o for o in floor[key] if o["MGTNO"] != r["MGTNO"] and o["open"] and o["area"] != 0]
        # 호가 같은 곳만. 호가 없으면 그 층 전체를 본다(다른 음식점이 있으면 아래에서 탈락)
        same = [o for o in others if place[o["MGTNO"]][1] == units] if units else others
        if any(not o["close"] or (o["close"] - r["open"]).days > 30 for o in same):
            continue  # 아직 영업 중인 가게가 같은 자리에 있음
        same = [o for o in same if o["open"] < r["open"]]
        if not same:
            continue
        p = max(same, key=lambda o: o["close"])
        gap = (r["open"] - p["close"]).days
        if sum(o["close"] == p["close"] for o in same) > 1 or gap > (365 if units else 90):
            continue
        if not units and (place[p["MGTNO"]][1] or not 0.5 <= p["area"] / r["area"] <= 2):
            continue
        if per_day[p["gu"], p["close"]] >= 20 or similar(p["BPLCNM"], r["BPLCNM"]) or reason("폐업", p):
            continue
        found[r["MGTNO"]] = p
    return found
