"""Reconcile public JDT results with the club calendar; no API key required."""
import argparse
import datetime as dt
import json
import re
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Kuala_Lumpur")
RESULTS = "https://johorsoutherntigers.my/calendar/2026-27-jdt-fc-calendar-results/"
SCHEDULE = "https://johorsoutherntigers.my/calendar/2026-27-jdtfc-schedule/"
START, END = dt.date(2026, 7, 1), dt.date(2027, 7, 1)

class Rows(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell = [], None, None
    def handle_starttag(self, tag, attrs):
        if tag == "tr": self.row = []
        elif tag == "td" and self.row is not None: self.cell = []
    def handle_data(self, data):
        if self.cell is not None: self.cell.append(data)
    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row, self.cell = None, None

def norm(name):
    s = unicodedata.normalize("NFKD", name).lower()
    return re.sub(r"[^a-z0-9]", "", s).removesuffix("fc")

def team(name):
    n = norm(name)
    return {"dpmm":"bruneidpmm", "daejeonhanacitizen":"daejeohanacitizen",
            "newcastleunitedjets":"newcastlejets",
            "persib":"persibbandung", "klcity":"kualalumpurcity"}.get(n,n)

def identity(m):
    return (team(m["opponent"]), m["competition"], m["venue"])

def parse(html, now):
    p = Rows(); p.feed(html)
    found = []
    for c in p.rows:
        if len(c) < 5 or not re.search(r"2026\s*/\s*27", c[4]): continue
        date = re.search(r"(202[67]-\d\d-\d\d)(?:\s+(\d\d:\d\d))?", c[0])
        if not date: continue
        try: day = dt.date.fromisoformat(date[1])
        except ValueError: continue
        if not START <= day < END: continue
        event = re.sub(r"^(?:Charity Cup|LS\s*\d+|ACLE\s*\d+|SC\s*\d+|FAC\s*(?:(?:QF|SF)\s*)?\d+)\s+", "", c[1], flags=re.I)
        sides = re.split(r"\s+vs\.?\s+", event, flags=re.I)
        if len(sides) != 2: continue
        is_jdt = lambda name: norm(name) in {"jdt", "johordarultazim"}
        home = is_jdt(sides[0])
        if home == is_jdt(sides[1]): continue
        opp = sides[1] if home else sides[0]
        league = c[3].lower()
        comp = next((v for k,v in [("super league","Liga Super"),("fa cup","Piala FA"),("champions league elite","ACLE"),("shopee cup","Shopee Cup"),("asean club","Shopee Cup"),("malaysia cup","Piala Malaysia"),("piala sumbangsih","Piala Sumbangsih")] if k in league), None)
        if not comp: continue
        row = dict(date=day.isoformat(), opponent=opp, competition=comp, venue="Home" if home else "Away")
        local = home or (comp in ("Liga Super","Piala FA","Piala Malaysia") and team(opp)!="bruneidpmm")
        score = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", c[2])
        if score and day <= now.date():
            a,b = map(int,score.groups())
            row.update(status="finished", jdtScore=a if home else b, opponentScore=b if home else a)
            if local and date[2]: row["time"]=date[2]
        elif day >= now.date():
            t = re.search(r"(\d{1,2}):(\d\d)\s*([ap]m)", c[2], re.I)
            if not t or not 1 <= int(t[1]) <= 12 or not 0 <= int(t[2]) < 60: continue
            # Never infer Malaysia time for overseas matches.
            row.update(status="notstarted")
            if local:
                row["time"] = f"{int(t[1])%12+(12 if t[3].lower()=='pm' else 0):02}:{t[2]}"
        else: continue
        found.append(row)
    return found

def confirmed(row):
    return type(row.get("jdtScore")) is int and type(row.get("opponentScore")) is int and row.get("status","finished")=="finished"

def merge(data, official, now):
    rows = list(data.get("fixtures",[])) + list(data.get("results",[])) + list(data.get("archivedFixtures",[]))
    for row in official:
        same = [i for i,x in enumerate(rows) if identity(x)==identity(row) and x["date"]==row["date"]]
        # A final result can resolve an old rescheduled placeholder, only if unambiguous.
        if not same and confirmed(row):
            same = [i for i,x in enumerate(rows) if identity(x)==identity(row) and not confirmed(x)
                    and abs((dt.date.fromisoformat(x["date"])-dt.date.fromisoformat(row["date"])).days)<=3]
        if len(same)>1: continue
        if same:
            i=same[0]; old=rows[i]
            if confirmed(old) and not confirmed(row): continue
            if old.get("status") in ("live","inprogress") and not confirmed(row): continue
            new = {**old, **row, "opponent":old["opponent"]}
            # On a date change without confirmed local kickoff, old kickoff is unreliable.
            if row["date"] != old["date"] and "time" not in row: new["time"]=""
            if not confirmed(row):
                new.pop("jdtScore",None); new.pop("opponentScore",None)
            rows[i]=new
        else:
            # Do not invent provider IDs or scores; overseas time remains unknown.
            rows.append({"time":"", **row})
    results=[]; fixtures=[]; archive=[]
    for x in rows:
        if confirmed(x): results.append(x); continue
        day=dt.date.fromisoformat(x["date"])
        # Keep overnight matches; do not mark unresolved matches as played.
        if day < now.date()-dt.timedelta(days=1) or x.get("status") in ("cancelled","canceled","finished"):
            archive.append(x)
        else: fixtures.append(x)
    key=lambda x:(x["date"], x.get("time") or "")
    return {**data,"fixtures":sorted(fixtures,key=key),"results":sorted(results,key=key,reverse=True),"archivedFixtures":sorted(archive,key=key)}

def fetch(url):
    with urlopen(Request(url,headers={"User-Agent":"JDT-Premium calendar reconciliation/1.0"}),timeout=30) as response:
        if not response.url.startswith("https://johorsoutherntigers.my/"): raise RuntimeError("Unexpected redirect")
        body = response.read(4_000_001)
        if len(body)>4_000_000: raise RuntimeError("Calendar response too large")
        return body.decode("utf-8", errors="replace")

def main():
    args=argparse.ArgumentParser()
    args.add_argument("--file",default="www/matches.json")
    args.add_argument("--results-html")
    args.add_argument("--schedule-html")
    args=args.parse_args()
    path=Path(args.file); data=json.loads(path.read_text())
    if data.get("season")!="2026/2027": raise RuntimeError("Calendar season changed; refusing update")
    now=dt.datetime.now(TZ)
    results=parse(Path(args.results_html).read_text() if args.results_html else fetch(RESULTS),now)
    if sum(confirmed(x) for x in results)<10: raise RuntimeError("Expected at least 10 official results; cache preserved")
    schedule=parse(Path(args.schedule_html).read_text() if args.schedule_html else fetch(SCHEDULE),now)
    # A partial official calendar never removes unmatched future fixtures.
    if not schedule: print("::warning::Official schedule returned no valid rows; retaining upcoming cache.")
    # Final results take precedence over schedule listings.
    merged=merge(data,schedule+results,now)
    merged["sources"]=list(dict.fromkeys(data.get("sources",[])+[RESULTS,SCHEDULE]))
    merged["officialCheckedAt"]=now.isoformat()
    if any(merged.get(k)!=data.get(k) for k in ("fixtures","results","archivedFixtures")):
        merged["updated"]=now.date().isoformat()
        # updatedAt remains the last sports API/live refresh, not this result check.
        merged["officialUpdatedAt"]=now.isoformat()
    tmp=path.with_suffix(".tmp"); tmp.write_text(json.dumps(merged,ensure_ascii=False,indent=2)+"\n"); tmp.replace(path)
    print(f"Official calendar verified: {sum(confirmed(x) for x in results)} final results; {len(schedule)} schedule rows. No live statistics were refreshed.")

if __name__=="__main__": main()
