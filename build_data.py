#!/usr/bin/env python3
"""Süper Lig maç istatistiğinden fantezi puanı hesaplar, public/season.json yazar.

Kaynak: ESPN'in açık maç servisi (resmi geliştirici servisi değildir).
Puan tablosu: tfffantezilig.com/yardim?tab=kurallar (2026-12-23'te okundu).
Kullanım: python3 pipeline/build_data.py   (ham yanıtlar pipeline/cache altında saklanır)
"""
import json, re, subprocess, sys, time, collections, datetime, html, unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
OUT = HERE / "public" / "season.json"                       # yayınlanan dosya
APP_COPY = HERE.parent / "Onbir" / "season.json"            # uygulama paketindeki çevrimdışı yedek (varsa)
BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/tur.1"
POS = {"Goalkeeper": "GK", "Defender": "DEF", "Midfielder": "MID", "Forward": "FWD"}
GOAL_PTS = {"GK": 10, "DEF": 6, "MID": 5, "FWD": 4}


def fetch(name, url, fresh=False):
    """Yanıtı önbelleğe alarak getirir. Bitmiş maç değişmez, o yüzden tekrar çekilmez."""
    f = CACHE / f"{name}.json"
    if f.exists() and not fresh:
        return json.loads(f.read_text())
    r = subprocess.run(["curl", "-sS", "--compressed", "--retry", "3", "-m", "30", "-A", "Mozilla/5.0", url],
                       capture_output=True, text=True)
    time.sleep(0.2)
    d = json.loads(r.stdout)
    if isinstance(d, dict) and d.get("code") and d.get("message"):
        raise RuntimeError(f"{name}: {d['message']}")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(r.stdout)
    return d


def prefetch(jobs):
    """(ad, url, tazele) listesini en çok 4 eşzamanlı istekle önbelleğe alır."""
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda j: fetch(*j), jobs))


def assign_weeks(rows):
    """Bütün sezonu (oynanan + oynanacak) tarih sırasıyla haftalara böler.
    Kaynak hafta numarası vermiyor: bir takım aynı haftada iki kez oynamaz, 3 günden uzun boşluk yeni haftadır."""
    n, seen, last = 1, set(), None
    for r in sorted(rows, key=lambda r: r["date"]):
        t = datetime.datetime.strptime(r["date"][:10], "%Y-%m-%d")
        if last and ((t - last).days > 3 or r["home"] in seen or r["away"] in seen):
            n, seen = n + 1, set()
        r["week"] = n
        seen |= {r["home"], r["away"]}
        last = t


def fold(s):
    """Türkçe ve aksanlı harfleri yalınlaştırır: 'Öztaşdelen' ve 'Oztasdelen' aynı anahtara düşer."""
    return "".join(c for c in unicodedata.normalize("NFD", s.replace("ı", "i").replace("İ", "I")) if not unicodedata.combining(c)).lower()


def fix_names(players, turkish):
    """Kaynak Türkçe harfleri düşürüyor ('Ugurcan Çakir'). Türk oyuncuların adı kelime kelime resmi yazıma çevrilir."""
    d = json.loads((HERE / "turkce_adlar.json").read_text())
    words, exact = d["kelime"], d["oyuncu"]
    for aid, p in players.items():
        raw = p.get("name") or ""
        toks = html.unescape(raw).split()
        if "&#" in raw or "\u0307" in raw:  # kaynağın büyük-küçük harf hatası: "Yi&#287;It", "Cemi̇L"
            toks = [t[0] + t[1:].replace("\u0307", "").lower() for t in toks]
        name = " ".join(toks)
        if aid in exact:
            name = exact[aid]
        elif toks and (aid in turkish or all(fold(t) in words for t in toks)):
            name = " ".join(words.get(fold(t), t) for t in toks)
        if name.endswith("oglu"): name = name[:-4] + "oğlu"  # yalnız Türkçe soyadlarında görülür
        p["name"] = name


def minute(clock):
    m = re.match(r"(\d+)", (clock or {}).get("displayValue", "") or "")
    return int(m.group(1)) if m else None


def pos_from_match(abbr):
    a = (abbr or "").upper()
    if a == "G": return "GK"
    if a.startswith("CD") or a in ("LB", "RB", "LWB", "RWB", "D", "SW"): return "DEF"
    if "M" in a: return "MID"
    if a in ("F", "LF", "RF", "CF", "S", "ST", "LW", "RW"): return "FWD"
    return None


def raw_points(s, pos):
    """Bonus hariç puan ve dökümü. s: oyuncunun maç istatistiği."""
    b = collections.OrderedDict()
    if s["min"] > 0:
        b["süre"] = 2 if s["min"] > 60 else 1
    if s["g"]: b["gol"] = s["g"] * GOAL_PTS[pos]
    if s["a"]: b["asist"] = s["a"] * 3
    if s["min"] >= 60 and s["gc"] == 0 and pos in ("GK", "DEF", "MID"):
        b["gol yememe"] = 4 if pos in ("GK", "DEF") else 1
    if pos == "GK" and s["sv"] >= 3: b["kurtarış"] = s["sv"] // 3
    if s["ps"]: b["penaltı kurtarma"] = s["ps"] * 5
    if s["pm"]: b["penaltı kaçırma"] = -2 * s["pm"]
    if pos in ("GK", "DEF") and s["gc"] >= 2: b["yenen gol"] = -(s["gc"] // 2)
    if s["yc"]: b["sarı kart"] = -s["yc"]
    if s["rc"]: b["kırmızı kart"] = -3 * s["rc"]
    if s["og"]: b["kendi kalesine"] = -2 * s["og"]
    return b


def main():
    sb = fetch("scoreboard_now", f"{BASE}/scoreboard", fresh=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    recent = (now - datetime.timedelta(days=4)).strftime("%Y%m%d")
    days = sorted({c[:10].replace("-", "") for c in sb["leagues"][0]["calendar"]})
    teams_raw = fetch("teams", f"{BASE}/teams")["sports"][0]["leagues"][0]["teams"]
    teams = {t["team"]["id"]: {"id": t["team"]["id"], "name": t["team"]["displayName"],
                               "abbr": t["team"].get("abbreviation")} for t in teams_raw}
    prefetch([(f"roster_{t}", f"{BASE}/teams/{t}/roster", True) for t in teams])  # transferler için hep taze
    base_pos, players, turkish = {}, {}, set()
    for tid in teams:
        ro = fetch(f"roster_{tid}", f"{BASE}/teams/{tid}/roster")
        for a in ro.get("athletes", []):
            p = POS.get((a.get("position") or {}).get("name"))
            if p: base_pos[a["id"]] = p
            if a.get("citizenship") == "Türkiye": turkish.add(a["id"])
            players[a["id"]] = {"id": a["id"], "name": a.get("displayName"), "team": tid, "pos": p}

    def stale(d):  # son 4 gün ve sonrası, ya da içinde bitmemiş maç kalan gün yeniden çekilir
        f = CACHE / f"day_{d}.json"
        return d >= recent or not f.exists() or any(
            not e["status"]["type"].get("completed") for e in json.loads(f.read_text()).get("events", []))
    prefetch([(f"day_{d}", f"{BASE}/scoreboard?dates={d}", True) for d in days if stale(d)])

    events, fixtures = [], []
    for d in days:
        j = fetch(f"day_{d}", f"{BASE}/scoreboard?dates={d}")
        for e in j.get("events", []):
            comp = e["competitions"][0]
            home = next(c for c in comp["competitors"] if c["homeAway"] == "home")
            away = next(c for c in comp["competitors"] if c["homeAway"] == "away")
            row = {"id": e["id"], "date": e["date"], "home": home["team"]["id"], "away": away["team"]["id"],
                   "hs": home.get("score"), "as": away.get("score"), "state": e["status"]["type"]["name"]}
            (events if e["status"]["type"].get("completed") else fixtures).append(row)
    events.sort(key=lambda r: r["date"]); fixtures.sort(key=lambda r: r["date"])

    assign_weeks(events + fixtures)
    # İstatistik maçtan sonra düzeltilebiliyor: son 4 günün maçları yeniden çekilir.
    prefetch([(f"match_{e['id']}", f"{BASE}/summary?event={e['id']}", e["date"][:10].replace("-", "") >= recent) for e in events])

    seen_pos = collections.defaultdict(collections.Counter)  # güncel kadroda olmayanlar için
    for ev in events:
        for side in fetch(f"match_{ev['id']}", f"{BASE}/summary?event={ev['id']}").get("rosters", []):
            for p in side.get("roster", []):
                mp = pos_from_match(p.get("position", {}).get("abbreviation"))
                if mp and p.get("starter"): seen_pos[p["athlete"]["id"]][mp] += 1
    for aid, c in seen_pos.items():
        base_pos.setdefault(aid, c.most_common(1)[0][0])

    # Resmi oyunun mevkileri kaynağınkinden önce gelir.
    local = HERE / "resmi_mevki.json"
    if local.exists():
        for aid, v in json.loads(local.read_text()).items():
            base_pos[aid] = v
            if aid in players: players[aid]["pos"] = v

    weeks = collections.OrderedDict()
    unknown_pos, event_types = set(), collections.Counter()
    for ev in events:
        s = fetch(f"match_{ev['id']}", f"{BASE}/summary?event={ev['id']}")
        # Kaynak aynı atış için iki olay yazar: "Missed" vuranı, "Saved" kurtaran kaleciyi gösterir.
        pen = collections.defaultdict(lambda: {"pm": 0, "ps": 0})
        for k in s.get("keyEvents", []):
            tt = (k.get("type") or {}).get("text", "")
            event_types[tt] += 1
            if tt in ("Penalty - Missed", "Penalty - Saved") and k.get("participants"):
                pen[k["participants"][0]["athlete"]["id"]]["pm" if tt.endswith("Missed") else "ps"] += 1
        stats, unused = {}, collections.defaultdict(list)
        for side in s.get("rosters", []):
            tid = side["team"]["id"]
            opp = ev["away"] if tid == ev["home"] else ev["home"]
            for p in side.get("roster", []):
                a = p["athlete"]; aid = a["id"]
                st = {x["name"]: x.get("value", 0) for x in p.get("stats", [])}
                if not st.get("appearances"):
                    unused[tid].append(aid)  # kadrodaydı ama oynamadı: "son maçta kadroda yoktu" hesabı için
                    continue
                subs = [minute(x.get("clock")) for x in p.get("plays", []) if x.get("substitution")]
                red = [minute(x.get("clock")) for x in p.get("plays", []) if x.get("redCard")]
                start = 0 if p.get("starter") else (subs[0] if subs else 90)
                outs = subs if p.get("starter") else subs[1:]
                end = min([m for m in (outs[:1] + red[:1]) if m is not None] or [90])
                mins = max(1, min(end, 90) - min(start or 0, 89))
                pos = base_pos.get(aid) or pos_from_match(p.get("position", {}).get("abbreviation"))
                if not pos: unknown_pos.add(a.get("displayName")); pos = "MID"
                players.setdefault(aid, {"id": aid, "name": a.get("displayName"), "team": tid, "pos": pos})
                if not players[aid].get("pos"): players[aid]["pos"] = pos
                stats[aid] = {"team": tid, "opp": opp, "home": tid == ev["home"], "match": ev["id"], "pos": pos,
                              "start": start or 0, "end": end, "min": mins,
                              "g": int(st.get("totalGoals", 0)), "a": int(st.get("goalAssists", 0)),
                              "sv": int(st.get("saves", 0)), "gc": int(st.get("goalsConceded", 0)),
                              "yc": int(st.get("yellowCards", 0)), "rc": int(st.get("redCards", 0)),
                              "og": int(st.get("ownGoals", 0)), "pm": pen[aid]["pm"] if aid in pen else 0, "ps": pen[aid]["ps"] if aid in pen else 0}
        for aid, st in stats.items():
            st["breakdown"] = raw_points(st, st["pos"]); st["raw"] = sum(st["breakdown"].values())
        for aid, st in stats.items():  # bonus: maçta kendinden yüksek puanlı kaç oyuncu var
            higher = sum(1 for o in stats.values() if o["raw"] > st["raw"])
            st["bonus"] = {0: 3, 1: 2, 2: 1}.get(higher, 0)
            if st["bonus"]: st["breakdown"]["bonus"] = st["bonus"]
            st["pts"] = st["raw"] + st["bonus"]
        w = weeks.setdefault(ev["week"], {"n": ev["week"], "matches": [], "scores": {}, "unused": {}})
        w["matches"].append({k: ev[k] for k in ("id", "date", "home", "away", "hs", "as")})
        w["unused"].update(unused)
        for aid, st in stats.items():
            for k in ("start", "end", "raw"): st.pop(k)
            if aid in w["scores"]:  # aynı haftada ikinci maç (hafta ataması şaşmış demektir)
                print("UYARI: aynı haftada iki maç", players[aid]["name"], ev["week"], file=sys.stderr)
            w["scores"][aid] = st

    for w in weeks.values():
        w["from"] = min(m["date"] for m in w["matches"]); w["to"] = max(m["date"] for m in w["matches"])
        by = collections.defaultdict(list)
        for aid, st in w["scores"].items(): by[st["pos"]].append((st["pts"], st["min"], aid))
        for v in by.values(): v.sort(reverse=True)
        best = None
        for d in range(3, 6):
            for m in range(2, 6):
                f = 10 - d - m
                if not 1 <= f <= 3: continue
                pick = by["GK"][:1] + by["DEF"][:d] + by["MID"][:m] + by["FWD"][:f]
                if len(pick) < 11: continue
                tot = sum(x[0] for x in pick)
                if best is None or tot > best["total"]:
                    best = {"formation": f"{d}-{m}-{f}", "total": tot, "players": [x[2] for x in pick]}
        w["bestXI"] = best

    fix_names(players, turkish)
    upcoming = collections.OrderedDict()
    for r in fixtures:
        upcoming.setdefault(r["week"], []).append({k: r[k] for k in ("id", "date", "home", "away")})
    out = {"generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "source": "ESPN açık maç servisi; puan resmi tabloyla tarafımızca hesaplanmıştır",
           "teams": list(teams.values()),
           "players": [p for p in players.values() if p.get("pos")],
           "weeks": list(weeks.values()),
           "upcoming": [{"n": n, "matches": m} for n, m in upcoming.items()]}
    old = json.loads(OUT.read_text()) if OUT.exists() else None
    if old and sum(len(w["matches"]) for w in old["weeks"]) > len(events):
        sys.exit("HATA: yeni veride eskisinden az maç var, dosya değiştirilmedi")
    if old and {**old, "generated": ""} == {**json.loads(json.dumps(out)), "generated": ""}:
        print("değişiklik yok")
    else:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
        print("yeni veri yazıldı")
    if APP_COPY.parent.exists():
        APP_COPY.write_text(OUT.read_text())
    print(f"maç {len(events)}, hafta {len(weeks)}, oyuncu {len(out['players'])}, gelecek maç {len(fixtures)}")
    print("hafta başına maç:", [len(w["matches"]) for w in weeks.values()])
    print("olay türleri:", dict(event_types))
    if unknown_pos: print("mevkisi bulunamayan:", sorted(unknown_pos))


if __name__ == "__main__":
    main()
