import datetime as dt
import importlib.util
import unittest
from pathlib import Path
p=Path(__file__).resolve().parents[1]/"scripts"/"sportsapi-pro-private.py"
if not p.exists(): p=Path(__file__).with_name("private.py")
spec=importlib.util.spec_from_file_location("private",p)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
NOW=dt.datetime(2026,12,26,10,tzinfo=m.TZ)
def profile(i):return {"id":i,"name":f"Player {i}","position":"M","height":180,"country":{"name":"Malaysia","alpha2":"MY"}}
def lineups():
    return {"confirmed":True,"home":{"formation":"4-4-2","players":[{"player":profile(1),"substitute":False,"statistics":{"rating":7.1,"totalPass":25}}]},"away":{"formation":"4-4-2","players":[{"player":profile(2),"substitute":False}]}}
def stats(): return {"statistics":[{"period":"ALL","groups":[{"statisticsItems":[{"key":"ballPossession","home":"60%","away":"40%","homeValue":60,"awayValue":40}]}]}]}
def snapshot():return {"teamId":22,"matches":{"fixtures":[],"results":[{"id":7,"proId":123,"status":"finished"}]},"details":{"7":{"fixture":{}}}}
class Api:
    def __init__(self,remaining=80):self.calls=3;self.remaining=remaining;self.paths=[]
    def get(self,path,**kw):
        self.calls+=1; self.remaining-=1; self.paths.append(path)
        if path.endswith("/players"): return {"players":[{"player":profile(i)} for i in range(1,13)]}
        if path.endswith("/lineups"):return lineups()
        if path.endswith("/incidents"):return {"incidents":[{"incidentType":"goal","time":18,"isHome":True,"player":profile(1)}]}
        if path.startswith("/match/"):return stats()
        if path.startswith("/players/"):return {"seasons":[{"uniqueTournament":{"id":1},"season":{"id":2},"team":{"id":22},"statistics":{"goals":2,"rating":7.4}}]}
class Tests(unittest.TestCase):
    def test_namespaces_and_normalizes(self):
        p=m.player_profile(profile(8),22)
        self.assertEqual(p["id"],"pro-8")
        self.assertEqual(p["team"]["id"],210860)
        self.assertEqual(p["position"],"midfielder")
    def test_lineup_and_stat_compatibility(self):
        l=m.match_lineups(lineups())
        self.assertEqual(l["home"]["players"][0]["statistics"]["passes"],25)
        self.assertEqual(m.match_statistics(stats())["periods"][0]["groups"][0]["items"][0]["home"]["value"],60)
    def test_stats_require_confirmed_team(self):
        b={"seasons":[{"uniqueTournament":{"id":1},"season":{"id":2},"team":{"id":999},"statistics":{"goals":2}}]}
        self.assertEqual(m.season_stats(b,{"Liga Super":("2026-12-26",1,2,"26/27")},22),[])
    def test_quota_budget_and_rotation(self):
        s=snapshot(); a=Api(); season={"Liga Super":("2026-12-26",1,2,"26/27")}
        m.collect_extras(a,s,NOW,season);self.assertEqual(len(a.paths),4);self.assertEqual(len(s["squadIds"]),12)
        b=Api();m.collect_extras(b,s,NOW,season);self.assertEqual(len(b.paths),4);self.assertEqual(s["extraBudget"]["calls"],8)
        self.assertEqual(sum(bool(p.get("statistics")) for p in s["profiles"].values()),4)
        c=Api();m.collect_extras(c,s,NOW,season);self.assertFalse(c.paths)
    def test_quota_reserve(self):
        s=snapshot();a=Api(35);m.collect_extras(a,s,NOW,{});self.assertFalse(a.paths)
    def test_missing_coverage_retains_cache(self):
        s=snapshot();s["details"]["7"]["statistics"]={"periods":[{"period":"all"}]}
        a=Api();a.get=lambda *args,**kwargs:None
        m.collect_extras(a,s,NOW,{})
        self.assertEqual(s["details"]["7"]["statistics"],{"periods":[{"period":"all"}]})
    def test_encrypted_profiles_roundtrip(self):
        s=snapshot();m.collect_extras(Api(),s,NOW,{})
        key=b'x'*32
        self.assertEqual(m.decrypt(m.encrypt(s,key),key),s)
if __name__=="__main__":unittest.main()
