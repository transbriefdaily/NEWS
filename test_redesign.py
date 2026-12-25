import json,unittest
from redesign_rules import *
from validate_news import validate
class T(unittest.TestCase):
    def setUp(self):
        with open('tests/fixtures/news14.json',encoding='utf-8') as f: self.d=json.load(f)
        self.s=self.d['newsList']
    def test_gate(self): self.assertEqual(publish_gate(self.s),[])
    def test_validate(self): self.assertEqual(validate(self.d),[])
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
