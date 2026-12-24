import datetime as dt
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import update_matches as m

NOW=dt.datetime(2026,12,25,8,tzinfo=m.TZ)
def html(date,event,score,league="Super League",season="2026/27"):
    return "<table><tr>"+"".join(f"<td>{v}</td>" for v in (date,event,score,league,season))+"</tr></table>"
def fixture(date,opp,venue="Home",**kw):
    return dict(date=date,opponent=opp,venue=venue,competition="Liga Super",status="notstarted",time="17:30",**kw)

class Official(unittest.TestCase):
    def test_rescheduled_result_preserves_identity(self):
        old=fixture("2026-12-20","Sabah FC",id=23,logo="cached")
        found=m.parse(html("2026-12-18 17:30:17 18/12/2026","LS11 JOHOR DARUL TA'ZIM vs SABAH FC","4 - 0"),NOW)
        data=m.merge({"fixtures":[old],"results":[]},found,NOW)
        self.assertEqual(data["fixtures"],[])
        self.assertEqual(data["results"][0]["id"],23)
        self.assertEqual(data["results"][0]["logo"],"cached")
        self.assertEqual(data["results"][0]["date"],"2026-12-18")
        self.assertEqual(data["results"][0]["jdtScore"],4)
    def test_away_score(self):
        found=m.parse(html("2026-12-12","LS10 PENANG FC vs JOHOR DARUL TA’ZIM","0 - 1"),NOW)
        self.assertEqual((found[0]["jdtScore"],found[0]["opponentScore"]),(1,0))
    def test_past_unknown_archives_not_invents_score(self):
        old=fixture("2026-12-20","Sabah FC")
        upcoming=fixture("2026-12-30","Melaka FC")
        data=m.merge({"fixtures":[old,upcoming],"results":[]},[],NOW)
        self.assertEqual(data["results"],[])
        self.assertEqual(data["fixtures"],[upcoming])
        self.assertEqual(data["archivedFixtures"],[old])
    def test_no_overseas_time_guess(self):
        rows=m.parse(html("2027-02-09","ACLE7 Newcastle Jets FC vs Johor Darul Ta'zim FC","6:45 PM","AFC Champions League Elite"),NOW)
        self.assertNotIn("time",rows[0])
    def test_finished_not_overwritten(self):
        old=fixture("2026-12-25","Sabah FC"); old.update(status="finished",jdtScore=1,opponentScore=0)
        data=m.merge({"fixtures":[],"results":[old]},[fixture("2026-12-25","Sabah FC")],NOW)
        self.assertEqual(data["results"],[old])
    def test_wrong_year_rejected(self):
        self.assertEqual(m.parse(html("2026-01-19","LS8 MELAKA FC vs JOHOR DARUL TA'ZIM","9:00 PM"),NOW),[])
    def test_exact_merge_idempotent(self):
        row=m.parse(html("2026-12-23","LS7 JOHOR DARUL TA'ZIM vs SELANGOR FC","4 - 0"),NOW)
        data=m.merge({"fixtures":[fixture("2026-12-23","Selangor FC",id=1)],"results":[]},row,NOW)
        self.assertEqual(m.merge(data,row,NOW),data)

if __name__=="__main__": unittest.main()
