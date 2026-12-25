import copy,json,tempfile,unittest
from pathlib import Path
from transbrief_v2.site import build_site,validate_site_input,json_ld
ROOT=Path(__file__).parents[1]
class SiteTests(unittest.TestCase):
    def setUp(self):
        self.bundle=json.loads((ROOT/'examples/preview-bundle.json').read_text())
        self.config={'siteUrl':'https://transbriefdaily.github.io/NEWS/','ga4MeasurementId':'G-ABC1234567'}
    def build(self,bundle=None,config=None):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        files=build_site(bundle or self.bundle,config or self.config,td.name)
        return Path(td.name),files
    def test_pages_and_assets(self):
        out,files=self.build()
        for f in ['index.html','taiwan.html','international.html','today.html','yesterday.html','support.html','font.html','404.html','feed.xml','sitemap.xml','share.svg']:
            self.assertIn(f,files)
        self.assertEqual(len([f for f in files if f.startswith('news-')]),14)
    def test_brand_nav_bilingual_source(self):
        out,_=self.build();html=(out/'index.html').read_text()
        self.assertIn('譯界簡報',html);self.assertIn('TRANSBRIEF',html)
        for label in ['首頁','台灣區','國際區','今日新聞','昨日短片','支持','字體']:self.assertIn(label,html)
        self.assertLess(html.index('我國即將'),html.index('Taiwan Implements'))
        self.assertIn('閱讀原文',html);self.assertIn('授權條款',html)
    def test_zone_counts_and_impact(self):
        out,_=self.build()
        self.assertEqual((out/'taiwan.html').read_text().count('<article'),7)
        self.assertEqual((out/'international.html').read_text().count('<article'),7)
        self.assertIn('在地影響',(out/'taiwan.html').read_text())
        self.assertIn('台灣影響',(out/'international.html').read_text())
    def test_voice_rules(self):
        out,_=self.build();home=(out/'index.html').read_text();tw=(out/'taiwan.html').read_text()
        self.assertIn('rate*0.85',home);self.assertIn('speechSynthesis.pause',home);self.assertIn('speechSynthesis.resume',home)
        self.assertIn('TransBriefPlayer',home);self.assertNotIn('預覽頁用來檢查',home)
        self.assertIn('預覽頁用來檢查',tw)
    def test_xss_and_jsonld(self):
        b=copy.deepcopy(self.bundle);b['stories'][0]['title']['zh']='<script>alert(1)</script>測試標題'
        out,_=self.build(b);html=(out/'index.html').read_text()
        self.assertNotIn('<script>alert(1)</script>測試',html);self.assertIn('&lt;script&gt;',html)
        self.assertNotIn('</script>',json_ld({'x':'</script>'}))
    def test_missing_source_blocked(self):
        b=copy.deepcopy(self.bundle);b['stories'][0]['source']['url']=''
        self.assertTrue(validate_site_input(b,self.config))
        with self.assertRaises(ValueError):self.build(b)
    def test_wrong_ga_blocked(self):
        c=dict(self.config,ga4MeasurementId='UA-123')
        self.assertTrue(validate_site_input(self.bundle,c))
    def test_rss_sitemap_share(self):
        out,_=self.build()
        self.assertIn('<rss',(out/'feed.xml').read_text());self.assertIn('taiwan.html',(out/'sitemap.xml').read_text())
        self.assertIn('譯界簡報',(out/'share.svg').read_text())
if __name__=='__main__':unittest.main()
