import json,unittest
from redesign_rules import *
from validate_news import validate
class T(unittest.TestCase):
    def setUp(self):
        with open('tests/fixtures/news14.json',encoding='utf-8') as f: self.d=json.load(f)
        self.s=self.d['newsList']
    def compliant_subset(self):
        # news14.json 是 2026-12-26「每區每來源≤2、每分類≤2」新規則之前
        # 的歷史版次（台灣區行政院4則），原樣保留供分區/鉤子/首頁測試；
        # 門檻全清斷言改用依新規則裁切的合規子集（台灣4+國際7）。
        kept=[]; counts={}
        for s in self.s:
            z=zone_of(s); sid=str(s.get('sourceId') or (s.get('source') or {}).get('id') or '')
            cat=str((s.get('category') or {}).get('zh') or '')
            c=counts.setdefault(z,{'s':{},'c':{}})
            if c['s'].get(sid,0)>=2 or c['c'].get(cat,0)>=2: continue
            c['s'][sid]=c['s'].get(sid,0)+1; c['c'][cat]=c['c'].get(cat,0)+1; kept.append(s)
        return kept
    def test_gate(self): self.assertEqual(publish_gate(self.compliant_subset()),[])
    def test_validate(self):
        d=json.loads(json.dumps(self.d)); d['newsList']=self.compliant_subset()
        self.assertEqual(validate(d),[])
    def test_validate_legacy7_transition(self):
        with open('tests/fixtures/news7-legacy.json',encoding='utf-8') as f: legacy=json.load(f)
        self.assertEqual(len(legacy['newsList']),7)
        self.assertEqual(validate(legacy),[])
    def test_zones(self):
        tw,intl=split_zones(self.s); self.assertEqual((len(tw),len(intl)),(7,7))
    def test_hook_taiwan(self):
        zh,en=pick_hook(self.s); self.assertIn('「',zh)
    def test_home_2plus1(self):
        big=pick_home_big(self.s); self.assertEqual([zone_of(x) for x in big],['taiwan','taiwan','international'])
    def test_home_fallback(self):
        s=json.loads(json.dumps(self.s))
        for x in s:
            if x['zone']=='taiwan': x['importance']=2
        self.assertEqual([zone_of(x) for x in pick_home_big(s)],['taiwan','international','international'])
    def test_impact_hide(self):
        self.assertFalse(impact_visible({'impact':{'kind':'none','zh':'','relevant':False}}))
    def test_dedupe_48(self):
        self.assertEqual(len(dedupe([{'url':'https://a','title':'x'}],['https://a'])),0)
        self.assertFalse(is_fresh('2020-01-01T00:00:00+08:00'))
if __name__=='__main__': unittest.main()
