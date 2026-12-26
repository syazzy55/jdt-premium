"""Personal JDT snapshot, encrypted before any disk write."""
import base64
import copy
import datetime as dt
import hashlib
import json
import os
import re
import time
import unicodedata
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BASE = "https://api.sportsapipro.com/v2/football"
AAD = b"JDT-Premium-private-v1"
TARGET = Path("www/jdt-private.json")
# Owner requested a one-time sync-code reset for this exact old envelope.
# Never reset a different snapshot automatically. The old encrypted blob stays in Git history.
RECOVERY_ENVELOPE_SHA256 = "f44554fe1f03fd0570ec93fafad73e093946a316cd36e304505e08bcf7a9168e"
TZ = ZoneInfo("Asia/Kuala_Lumpur")
SEASON_START = dt.date(2026, 7, 1)
LEAGUES = ("Liga Super", "ACLE", "Shopee Cup")
class SafeError(Exception): pass
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl): return None
def b64(b): return base64.b64encode(b).decode("ascii")
def decode_key(key):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", key): raise SafeError("JDT_SYNC_KEY must be the 43-character code generated in the app.")
    try: data = base64.urlsafe_b64decode(key + "=")
    except ValueError: raise SafeError("Invalid sync code.") from None
    if len(data) != 32 or base64.urlsafe_b64encode(data).decode().rstrip("=") != key: raise SafeError("Invalid sync code.")
    return data
def encrypt(payload, key):
    nonce = os.urandom(12)
    return {"v":1, "nonce":b64(nonce), "ciphertext":b64(AESGCM(key).encrypt(nonce, json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(), AAD))}
def decrypt(envelope, key):
    try:
        if envelope.get("v") != 1: raise ValueError()
        return json.loads(AESGCM(key).decrypt(base64.b64decode(envelope["nonce"], validate=True),base64.b64decode(envelope["ciphertext"],validate=True),AAD))
    except Exception: raise SafeError("Cannot decrypt existing snapshot. Check sync code; existing snapshot preserved.") from None
def read(path): return json.loads(Path(path).read_text(encoding="utf-8"))
def norm(value): return re.sub(r"[^a-z0-9]", "", str(value or "").lower())
def opp_key(name):
    n=norm(unicodedata.normalize("NFKD",str(name or "")).replace("đ","d").replace("Đ","D"))
    n=re.sub(r"^(clb|fc)(?=[a-z])","",n)
    n=n.removesuffix("footballclub")
    aliases={"klcity":"kualalumpurcity","klcityfc":"kualalumpurcity","kualalumpurcityfc":"kualalumpurcity","conganhanoifc":"conganhanoi","conganhand":"conganhanoi","cahn":"conganhanoi","cahnfc":"conganhanoi","hanoipolice":"conganhanoi","hanoipolicefc":"conganhanoi","lcs":"lioncitysailors","lcsfc":"lioncitysailors","lioncity":"lioncitysailors","ratchaburifc":"ratchaburi","penangfc":"penang","sabahfc":"sabah","selangorfootballclub":"selangor","selangorfc":"selangor","melakafc":"melaka","persibbandung":"persib","terengganufc":"terengganu","bruneidpmmfc":"bruneidpmm","kuchingcityfc":"kuchingcity","shanunitedfc":"shanunited","negerisembilanfc":"negerisembilan","kelantanredwarriorfc":"kelantanredwarrior"}
    return aliases.get(n,n.removesuffix("fc"))
def league_name(t):
    canonical=t.get("uniqueTournament") or {}
    n=" ".join(norm(x.get("name")) for x in (t,canonical))
    cat=norm((t.get("category") or {}).get("name"))
    if ("superleague" in n or "ligasuper" in n) and cat=="malaysia": return "Liga Super"
    if "afcchampionsleagueelite" in n or ("afcchampionsleague" in n and "two" not in n and "women" not in n): return "ACLE"
    if "aseanclubchampionship" in n or "shopeecup" in n: return "Shopee Cup"
    if "facup" in n and cat=="malaysia": return "Piala FA"
    if "malaysiacup" in n or "pialamalaysia" in n: return "Piala Malaysia"
    if "charityshield" in n or "supercup" in n and cat=="malaysia": return "Piala Sumbangsih"
    return str(canonical.get("name") or t.get("name") or "Lain-lain")
class Api:
    def __init__(self,key):
        self.key=key; self.opener=build_opener(NoRedirect()); self.calls=0; self.remaining=0
    def get(self,path, optional=False, retry=True):
        if not path=="/status" and (self.calls>=12 or self.remaining<=12):
            if optional: return None
            raise SafeError("Free-plan request reserve reached. Existing data preserved.")
        if self.calls: time.sleep(7)
        self.calls+=1
        if path!="/status": self.remaining-=1
        try:
            request=Request(BASE+path,headers={"x-api-key":self.key,"Accept":"application/json","User-Agent":"JDT-Premium-Private/3.0"})
            with self.opener.open(request, timeout=45) as response: raw=json.load(response)
        except HTTPError as e:
            if e.code in (502,503,504) and retry and self.calls<12:
                print("Temporary API timeout; retry once.")
                return self.get(path,optional,False)
            if optional and e.code in (404,502,503,504): return None
            raise SafeError(f"API HTTP {e.code}; no plaintext data written.") from None
        except (URLError,TimeoutError,ValueError):
            if optional: return None
            raise SafeError("API connection or JSON error.") from None
        if not isinstance(raw,dict) or raw.get("success") is False:
            if optional: return None
            raise SafeError("API response not successful.")
        body=raw.get("data",raw)
        if not isinstance(body,dict):
            if optional: return None
            raise SafeError("Unexpected API response.")
        return body
    def status(self):
        d=self.get("/status")
        usage=d.get("usage") or {}
        limit=usage.get("daily_limit")
        remaining=usage.get("remaining")
        if not isinstance(remaining,int) or not isinstance(limit,int): raise SafeError("Cannot confirm remaining API quota.")
        self.remaining=min(remaining,100)
        print("API authenticated; conservative quota guard active.")
    def discover(self):
        for query in ("Johor","Johor Darul Ta'zim"):
            d=self.get("/search?"+urlencode({"q":query}))
            found=set()
            for row in d.get("results",[]):
                e=row.get("entity") or {}; country=e.get("country") or {}
                if row.get("type")=="team" and norm(e.get("name")) in {"johordarultazim","johordarultazimfc","johordt","johordtfc"} and country.get("alpha2") in (None,"","MY") and norm(country.get("name")) in ("","malaysia") and e.get("gender") in (None,"","M") and type(e.get("id")) is int:
                    found.add(e["id"])
            if len(found)==1: return found.pop()
        raise SafeError("JDT senior team not uniquely confirmed.")
def event_item(event, team_id):
    home=event.get("homeTeam") or {}; away=event.get("awayTeam") or {}
    if team_id not in (home.get("id"),away.get("id")): return None
    if type(event.get("id")) is not int or type(event.get("startTimestamp")) not in (int,float): return None
    local=dt.datetime.fromtimestamp(event["startTimestamp"],TZ)
    if local.date()<SEASON_START or local.date()>dt.datetime.now(TZ).date()+dt.timedelta(days=365): return None
    status=(event.get("status") or {}).get("type")
    if status not in ("finished","notstarted","inprogress","live","postponed","cancelled","canceled","interrupted"): return None
    ishome=home.get("id")==team_id
    opp=away if ishome else home
    if not opp.get("name"): return None
    comp=league_name(event.get("tournament") or {})
    item={"id":"pro-"+str(event["id"]),"proId":event["id"],"date":local.strftime("%Y-%m-%d"),"time":local.strftime("%H:%M"),"opponent":opp["name"],"venue":"Home" if ishome else "Away","competition":comp,"status":status}
    if status in ("finished","inprogress","live"):
        hs=(event.get("homeScore") or {}).get("current"); aws=(event.get("awayScore") or {}).get("current")
        if type(hs) is int and type(aws) is int and hs>=0 and aws>=0:
            item["jdtScore"],item["opponentScore"]=(hs,aws) if ishome else (aws,hs)
        elif status=="finished": return None
    venue=event.get("venue") or {}
    if isinstance(venue,dict) and venue.get("name"): item["stadium"]=venue["name"]
    return item
def match_key(x): return (x.get("date"),opp_key(x.get("opponent")),x.get("competition"),x.get("venue"))
def is_confirmed_result(row):
    return row.get("status")=="finished" and type(row.get("jdtScore")) is int and type(row.get("opponentScore")) is int

def expired_fixture(row,now):
    # Keep today's fixtures and late-night matches for six hours across midnight.
    # A past fixture with no confirmed score is archived, not converted into a result.
    try: day=dt.date.fromisoformat(row["date"])
    except (KeyError,TypeError,ValueError): return False
    if day>=now.date(): return False
    try: start=dt.datetime.fromisoformat(row["date"]+"T"+row["time"]).replace(tzinfo=TZ)
    except (KeyError,TypeError,ValueError): return True
    return start+dt.timedelta(hours=6)<=now

def has_confirmed_counterpart(row,results):
    # Do not discard a different provider event merely because it has the same opponent/date.
    pid=row.get("proId")
    return any((pid is not None and pid==r.get("proId")) or ((pid is None or r.get("proId") is None) and match_key(row)==match_key(r)) for r in results)

def merge_matches(old,items,now):
    allrows=copy.deepcopy(old.get("fixtures",[])+old.get("results",[])+old.get("archivedFixtures",[]))
    for item in items:
        # Exact provider ID wins; fallback matching is allowed only for a legacy row
        # without a provider ID. This also allows archived fixtures to reappear if rescheduled.
        candidates=[i for i,x in enumerate(allrows) if x.get("proId")==item["proId"]]
        if not candidates: candidates=[i for i,x in enumerate(allrows) if x.get("proId") is None and match_key(x)==match_key(item)]
        if len(candidates)>1:
            finished=[i for i in candidates if is_confirmed_result(allrows[i])]
            if len(finished)==1 and item.get("status")=="finished": candidates=finished
            else: continue
        if candidates:
            i=candidates[0]; prev=allrows[i]
            # A stale scheduled/ongoing record can never undo a final result.
            if prev.get("status")=="finished" and item["status"]!="finished": continue
            item={**item,"id":prev.get("id") or item["id"],"opponent":prev.get("opponent") or item["opponent"]}
            # Keep existing user-supplied logo and stadium if the new API lacks them.
            for key in ("logo","stadium","seasonLabel"):
                if key in prev and key not in item: item[key]=prev[key]
            allrows[i]=item
        else: allrows.append(item)
    results=[x for x in allrows if is_confirmed_result(x)]
    fixtures=[]; archive=[]
    for row in allrows:
        if is_confirmed_result(row) or has_confirmed_counterpart(row,results): continue
        if row.get("status") in ("finished","canceled","cancelled") or expired_fixture(row,now): archive.append(row)
        else: fixtures.append(row)
    sortkey=lambda x:(x["date"],x.get("time") or "")
    return {**old,"fixtures":sorted(fixtures,key=sortkey),"results":sorted(results,key=sortkey,reverse=True),"archivedFixtures":sorted(archive,key=sortkey),"updated":now.date().isoformat(),"updatedAt":now.isoformat()}
def table(data,team_id,league,year,now):
    entries=data.get("standings")
    if not isinstance(entries,list) or not entries: return None
    groups=[]
    if all(isinstance(r,dict) and "teamId" in r for r in entries): entries=[{"name":league,"rows":entries}]
    for group in entries:
        rows=[]
        if not isinstance(group,dict): continue
        for r in group.get("rows",[]):
            t=r.get("team") or {}; ident=t.get("id",r.get("teamId")); name=t.get("name",r.get("teamName"))
            if type(ident) is not int or not name or type(r.get("position")) is not int: continue
            gf=r.get("scoresFor",r.get("goalsFor")); ga=r.get("scoresAgainst",r.get("goalsAgainst"))
            gd=gf-ga if type(gf) is int and type(ga) is int else r.get("scoreDifference")
            rows.append({"position":r["position"],"team":{"id":210860 if ident==team_id else "pro-"+str(ident),"name":name},"played":r.get("matches",r.get("played")),"wins":r.get("wins",r.get("won")),"draws":r.get("draws",r.get("drawn")),"losses":r.get("losses",r.get("lost")),"scoreDifference":gd,"points":r.get("points")})
        if rows: groups.append({"name":group.get("name") or group.get("tournament",{}).get("name") or league,"rows":rows})
    if not groups or not any(r["team"]["id"]==210860 for g in groups for r in g["rows"]): return None
    return {"season":str(year),"groups":groups,"updated":now.isoformat()}
def event_info(event,item,now):
    out={"fixture":{"status":{"description":(event.get("status") or {}).get("description")}},"updated":now.isoformat()}
    for k in ("venue","referee","homeManager","awayManager"):
        value=event.get(k) or {}
        if isinstance(value,dict) and isinstance(value.get("name"),str): out["fixture"][k]={"name":value["name"]}
    return out
# Extra calls are optional: never sacrifice the live/fixture budget or discard
# a successfully refreshed core snapshot because coverage is absent.
EXTRA_DAILY_MAX = 8
EXTRA_RUN_MAX = 4
EXTRA_RESERVE = 35

def fields(obj, keys):
    return {k:obj[k] for k in keys if isinstance(obj.get(k),(str,int,float)) and not isinstance(obj[k],bool)}

def player_profile(p, team_id=None, jersey=None):
    if not isinstance(p,dict) or type(p.get("id")) is not int or not isinstance(p.get("name"),str) or not p["name"].strip(): return None
    out=fields(p,("name","shortName","preferredFoot"))
    out["id"]="pro-"+str(p["id"])
    pos=p.get("position")
    if pos in ("G","D","M","F"):
        out["positionCode"]=pos
        out["position"]={"G":"goalkeeper","D":"defender","M":"midfielder","F":"forward"}[pos]
    number=jersey if jersey is not None else p.get("jerseyNumber")
    if isinstance(number,(str,int)): out["jerseyNumber"]=str(number)
    if type(p.get("height")) in (int,float) and 100<=p["height"]<=230: out["heightCm"]=p["height"]
    country=p.get("country") or {}
    if isinstance(country,dict) and isinstance(country.get("name"),str):
        out["country"]={"name":country["name"],"code":str(country.get("alpha2","")).upper()}
    for source,dest in (("dateOfBirthTimestamp","dateOfBirth"),("contractUntilTimestamp","contractUntil")):
        if type(p.get(source)) in (int,float):
            try: out[dest]=dt.datetime.fromtimestamp(p[source],dt.timezone.utc).date().isoformat()
            except (ValueError,OverflowError,OSError): pass
    value=p.get("proposedMarketValueRaw") or {}
    if isinstance(value,dict) and type(value.get("value")) in (int,float) and isinstance(value.get("currency"),str):
        out["marketValue"]={"amount":value["value"],"currency":value["currency"]}
    if team_id is not None: out["team"]={"id":210860,"name":"Johor Darul Ta'zim"}
    return out

STAT_ALIASES={"rating":"averageRating","matches":"appearances","totalPasses":"passes","cleanSheet":"cleanSheets","totalDuelsWon":"duelsWon","totalDuelsWonPercentage":"duelsWonPercentage","shotsOnTarget":"shotsOnGoal","goalAssist":"assists","totalPass":"passes","accuratePass":"accuratePasses","totalTackle":"tackles","interceptionWon":"interceptions","duelWon":"duelsWon"}
STAT_KEYS=("goals","assists","appearances","minutesPlayed","averageRating","accuratePassesPercentage","tackles","cleanSheets","topSpeedKmh","kilometersCovered","duelsWonPercentage","successfulDribblesPercentage","rating","passes","shotsOnGoal","interceptions","saves","successfulDribbles","accuratePasses","keyPasses","totalShots","touches","duelsWon","yellowCards","redCards")
def player_stats(data):
    if not isinstance(data,dict): return {}
    d={**data}
    for a,b in STAT_ALIASES.items():
        if b not in d and a in d: d[b]=d[a]
    return {k:d[k] for k in STAT_KEYS if type(d.get(k)) in (int,float) and d[k]>=0}

def season_stats(body, seasons, team_id):
    rows=body.get("seasons") if isinstance(body,dict) else None
    if not isinstance(rows,list): return []
    allowed={(tid,sid):(name,year) for name,(_,tid,sid,year) in seasons.items()}
    result=[]
    for row in rows:
        if not isinstance(row,dict): continue
        league=row.get("uniqueTournament") or {}; season=row.get("season") or {}; team=row.get("team") or {}
        if not all(isinstance(x,dict) for x in (league,season,team)): continue
        ids=(league.get("id"),season.get("id"))
        # Never label statistics of a former club as JDT.
        if ids not in allowed or team.get("id")!=team_id: continue
        stats=player_stats(row.get("statistics"))
        if not stats: continue
        name,year=allowed[ids]
        result.append({"league":{"id":"pro-"+str(ids[0]),"name":name},"season":{"id":"pro-"+str(ids[1]),"year":str(year or "")},"team":{"id":210860,"name":"Johor Darul Ta'zim"},"type":"overall","statistics":stats})
    return result

def match_statistics(body):
    rows=body.get("statistics") if isinstance(body,dict) else None
    if not isinstance(rows,list): return None
    periods=[]
    names={"totalShotsOnGoal":"totalShots","bigChanceCreated":"bigChances","goalkeeperSaves":"saves"}
    for p in rows:
        if not isinstance(p,dict): continue
        period={"ALL":"all","1ST":"period1","2ND":"period2"}.get(p.get("period"))
        if not period: continue
        groups=[]
        for g in p.get("groups") or []:
            if not isinstance(g,dict): continue
            items=[]
            for item in g.get("statisticsItems") or []:
                if not isinstance(item,dict) or not isinstance(item.get("key"),str): continue
                key=names.get(item["key"],item["key"])
                a,b=item.get("homeValue"),item.get("awayValue")
                if type(a) not in (int,float) or type(b) not in (int,float): continue
                items.append({"key":key,"home":{"value":a,"display":str(item.get("home",a))},"away":{"value":b,"display":str(item.get("away",b))}})
            if items: groups.append({"name":str(g.get("groupName","")),"items":items})
        if groups: periods.append({"period":period,"groups":groups})
    return {"periods":periods} if periods else None

def match_lineups(body):
    if not isinstance(body,dict): return None
    out={"confirmed":body.get("confirmed") is True}
    for side in ("home","away"):
        group=body.get(side)
        if not isinstance(group,dict) or not isinstance(group.get("players"),list): continue
        players=[]
        for row in group["players"]:
            if not isinstance(row,dict): continue
            p=player_profile(row.get("player"),jersey=row.get("shirtNumber",row.get("jerseyNumber")))
            if not p or type(row.get("substitute")) is not bool: continue
            stats=player_stats(row.get("statistics"))
            entry={"player":p,"jerseyNumber":p.get("jerseyNumber",""),"substitute":row["substitute"],"statistics":stats}
            if "rating" in stats: entry["rating"]=stats["rating"]
            players.append(entry)
        if players: out[side]={"formation":str(group.get("formation") or ""),"players":players}
    return out if "home" in out and "away" in out else None

def match_events(body):
    rows=body.get("incidents") if isinstance(body,dict) else None
    if not isinstance(rows,list): return None
    out=[]
    for row in rows:
        if not isinstance(row,dict) or row.get("incidentType") not in ("goal","card","substitution","period"): continue
        kind=row["incidentType"]; e={"type":kind}
        if type(row.get("time")) is int: e["minute"]=row["time"]
        if type(row.get("addedTime")) is int and 0<row["addedTime"]<60: e["addedMinute"]=row["addedTime"]
        if type(row.get("isHome")) is bool: e["side"]="home" if row["isHome"] else "away"
        if kind=="card": e["detail"]="red" if row.get("incidentClass") in ("red","yellowRed") else "yellow"
        for k in ("player","playerIn","playerOut"):
            p=player_profile(row.get(k))
            if p: e[k]={"id":p["id"],"name":p["name"]}
        if isinstance(row.get("text"),str): e["text"]=row["text"]
        assist=player_profile(row.get("assist1"))
        if assist: e["assistNames"]=[assist["name"]]
        out.append(e)
    return sorted(out,key=lambda x:(x.get("minute",0),x.get("addedMinute",0))) if out else None

def collect_extras(api,snapshot,now,seasons):
    day=now.date().isoformat()
    budget=snapshot.get("extraBudget") or {}
    if budget.get("day")!=day: budget={"day":day,"calls":0}
    start=api.calls; blocked=False
    def get(path):
        nonlocal blocked
        if blocked or budget["calls"]>=EXTRA_DAILY_MAX or api.calls-start>=EXTRA_RUN_MAX or api.remaining<=EXTRA_RESERVE or api.calls>=12: return None,False
        before=api.calls
        try: body=api.get(path,optional=True,retry=False)
        except SafeError:
            blocked=True; body=None
            print("Optional Pro enrichment paused; core sync retained.")
        finally: budget["calls"]+=api.calls-before
        return body,api.calls>before
    snapshot["extraBudget"]=budget
    profiles=snapshot.setdefault("profiles",{})
    team_id=snapshot["teamId"]
    last=snapshot.get("squadChecked","")
    if last!=day:
        body,attempted=get(f"/teams/{team_id}/players")
        if attempted:
            snapshot["squadChecked"]=day
            rows=body.get("players") if isinstance(body,dict) else None
            valid={}
            for row in rows or []:
                if not isinstance(row,dict): continue
                p=player_profile(row.get("player"),team_id,row.get("jerseyNumber"))
                if p: valid[p["id"]]=p
            if len(valid)>=11:
                snapshot["squadIds"]=list(valid)
                for k,p in valid.items():
                    old=profiles.get(k,{})
                    profiles[k]={**old,"profile":{**old.get("profile",{}),**p},"updated":now.isoformat(),"source":"SportsAPI Pro"}
    # Recent completed matches and current live fixture, one endpoint at a time.
    matches=snapshot["matches"]
    active=[x for x in matches["fixtures"] if x.get("status") in ("live","inprogress")]
    targets=active+matches["results"][:1]
    for item in targets:
        pid=item.get("proId")
        if type(pid) is not int: continue
        ident=str(item["id"]); d=snapshot["details"].setdefault(ident,{"fixture":{}})
        marks=d.setdefault("proChecks",{})
        for endpoint,key,convert in (("lineups","lineups",match_lineups),("statistics","statistics",match_statistics),("incidents","events",match_events)):
            mark=marks.get(key,{})
            if mark.get("day")==day: continue
            if item.get("status")=="finished" and mark.get("final") is True: continue
            body,attempted=get(f"/match/{pid}/{endpoint}")
            if not attempted: continue
            marks[key]={"day":day,"final":False}
            value=convert(body)
            if value:
                d[key]=value; d["proDetailsUpdated"]=now.isoformat()
                marks[key]["final"]=item.get("status")=="finished"
    # Refresh seasonal statistics for the least recently checked players.
    for ident in sorted(snapshot.get("squadIds",[]),key=lambda k:profiles.get(k,{}).get("statsChecked","")):
        entry=profiles.get(ident,{})
        if entry.get("statsChecked")==day: continue
        if not re.fullmatch(r"pro-\d+",ident): continue
        body,attempted=get("/players/"+ident[4:]+"/statistics")
        if not attempted: break
        entry["statsChecked"]=day
        stats=season_stats(body,seasons,team_id)
        if stats: entry["statistics"]=stats; entry["statsUpdated"]=now.isoformat()
    print(f"Pro enrichment: squad {len(snapshot.get('squadIds',[]))}; profiles {len(profiles)}; season stats {sum(bool(x.get('statistics')) for x in profiles.values())}; match lineups {sum(bool(x.get('lineups')) for x in snapshot['details'].values())}; match stats {sum(bool(x.get('statistics')) for x in snapshot['details'].values())}; extra calls today {budget['calls']}/{EXTRA_DAILY_MAX}.")

def get_initial():
    return {"schema":1,"teamId":None,"matches":read("www/matches.json"),"standings":{},"details":{},"lastStandings":None}
def should_run(snapshot,now,manual):
    if manual or not TARGET.exists(): return True
    last=dt.datetime.fromisoformat(snapshot["matches"]["updatedAt"])
    if now-last >= dt.timedelta(minutes=55): return True
    for m in snapshot["matches"]["fixtures"]:
        try: start=dt.datetime.fromisoformat(m["date"]+"T"+m["time"]).replace(tzinfo=TZ)
        except (KeyError,ValueError,TypeError): continue
        if start-dt.timedelta(minutes=25)<=now<=start+dt.timedelta(hours=3): return now-last>=dt.timedelta(minutes=12)
    return False
def collect(api,snapshot,now):
    api.status()
    team_id=snapshot.get("teamId") or api.discover()
    snapshot["teamId"]=team_id
    events=[]
    for side in ("last","next"):
        d=api.get(f"/teams/{team_id}/events/{side}/0")
        rows=d.get("events")
        if not isinstance(rows,list): raise SafeError("Unexpected event structure.")
        events+=rows
    # During initial import, one more recent page if available within budget.
    if not snapshot.get("lastStandings") and api.remaining>25:
        d=api.get(f"/teams/{team_id}/events/last/1",optional=True)
        if d and isinstance(d.get("events"),list): events+=d["events"]
    items=[]; seen=set(); seasons={}
    for e in events:
        if not isinstance(e,dict): continue
        item=event_item(e,team_id)
        if not item or item["proId"] in seen: continue
        seen.add(item["proId"]); items.append(item)
        season=e.get("season") or {}; tournament=e.get("tournament") or {}; unique=tournament.get("uniqueTournament") or {}
        if item["competition"] in LEAGUES and type(unique.get("id")) is int and type(season.get("id")) is int:
            prev=seasons.get(item["competition"])
            if not prev or item["date"]>prev[0]: seasons[item["competition"]]=(item["date"],unique["id"],season["id"],season.get("name") or season.get("year"))
    if not items or not any(x["status"]=="finished" for x in items): raise SafeError("No valid JDT results; keep existing snapshot.")
    snapshot["matches"]=merge_matches(snapshot["matches"],items,now)
    print("Schedule cleanup: archived unresolved/removed fixtures:",len(snapshot["matches"].get("archivedFixtures",[])))
    # Store only small, display-normalized fields; never the raw response.
    for e in events:
        if not isinstance(e,dict): continue
        target=next((m for m in snapshot["matches"]["fixtures"]+snapshot["matches"]["results"] if m.get("proId")==e.get("id")),None)
        if target:
            ident=str(target["id"]); prior=snapshot["details"].get(ident,{})
            snapshot["details"][ident]={**prior,**event_info(e,target,now)}
    # Update tables at most daily (three requests, using real season IDs in match records).
    if snapshot.get("lastStandings")!=now.date().isoformat():
        all_ok=True
        for league in LEAGUES:
            meta=seasons.get(league)
            if not meta: all_ok=False; continue
            _,tid,sid,year=meta
            d=api.get(f"/tournament/{tid}/season/{sid}/standings",optional=True)
            parsed=table(d,team_id,league,year,now) if d else None
            if parsed: snapshot["standings"][league]=parsed
            else: all_ok=False
        # Avoid repeated optional calls on every refresh even if a competition has no table.
        snapshot["lastStandings"]=now.date().isoformat()
        print("Standings:", "all three validated" if all_ok else "only validated tables retained")
    try:
        collect_extras(api,snapshot,now,seasons)
    except Exception:
        print("Optional Pro enrichment unavailable; core sync retained.")
    snapshot["schema"]=1
    return snapshot
def load_snapshot(key, dry=False):
    if dry or not TARGET.exists():
        return get_initial(), False
    raw = TARGET.read_bytes()
    envelope = json.loads(raw)
    try:
        return decrypt(envelope, key), False
    except SafeError:
        if hashlib.sha256(raw).hexdigest() != RECOVERY_ENVELOPE_SHA256:
            raise
        # Rebuild from the baseline and API only for the explicitly approved blob.
        # Do not replace the previous snapshot unless collect() and encryption succeed.
        print("Approved one-time sync-code reset: rebuilding from baseline and SportsAPI Pro.")
        return get_initial(), True

def main():
    key_text=os.environ.get("JDT_SYNC_KEY","").strip()
    event=os.environ.get("GITHUB_EVENT_NAME","")
    dry=not key_text and event=="push"
    if not key_text and not dry:
        print("Waiting for JDT_SYNC_KEY; skipped without API requests."); return
    enc_key=os.urandom(32) if dry else decode_key(key_text)
    snapshot,recovery=load_snapshot(enc_key,dry)
    now=dt.datetime.now(TZ)
    if not should_run(snapshot,now,recovery or event in ("push","workflow_dispatch")):
        print("Outside update window; no API calls."); return
    api_key=os.environ.get("SPORTSAPI_PRO_KEY","").strip()
    if not api_key: raise SafeError("SPORTSAPI_PRO_KEY missing.")
    api=Api(api_key)
    snapshot=collect(api,snapshot,now)
    envelope=encrypt(snapshot,enc_key)
    if decrypt(envelope,enc_key)!=snapshot: raise SafeError("Encryption verification failed.")
    if dry:
        print("Dry run: snapshot validated and encrypted in memory; no file written.")
    else:
        tmp=TARGET.with_suffix(".tmp")
        tmp.write_text(json.dumps(envelope,separators=(",",":"))+"\n",encoding="utf-8")
        tmp.replace(TARGET)
        print("Encrypted personal snapshot ready; no plaintext written.")
    print("API calls used in this run:",api.calls)
if __name__=="__main__":
    try: main()
    except SafeError as e: raise SystemExit(str(e)) from None
    except Exception: raise SystemExit("Unexpected private sync error; no data details logged.") from None

