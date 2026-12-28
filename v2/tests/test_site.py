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
        # 英文倍率 2026-12-27 使用者指示對齊初手版 0.75（原 0.85 斷言隨之遷移）
        self.assertIn('rate*0.75',home);self.assertNotIn('rate*0.85',home)
        self.assertIn('speechSynthesis.pause',home);self.assertIn('speechSynthesis.resume',home)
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

class FormalParityTests(unittest.TestCase):
    def setUp(self):
        self.bundle=json.loads((ROOT/'examples/preview-bundle.json').read_text())
        self.config={'siteUrl':'https://transbriefdaily.github.io/NEWS/','ga4MeasurementId':'G-ABC1234567'}
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        build_site(self.bundle,self.config,td.name);self.out=Path(td.name)
    def page(self,name): return (self.out/name).read_text()
    def test_social_support_links(self):
        home=self.page('index.html');support=self.page('support.html')
        self.assertIn('yt-big',home);self.assertIn('youtube.com/@TransBriefDaily?sub_confirmation=1',home)
        self.assertIn('social-icons',home);self.assertIn('facebook.com/profile.php?id=61597968384284',home)
        self.assertIn('instagram.com/transbrief/',home)
        self.assertIn('https://portaly.cc/transbriefdaily/support',support)
        self.assertIn('https://portaly.cc/transbriefdaily/support',home)
        self.assertIn('newsletter-form',home);self.assertIn('substack.com/api/v1/free',home)
    def test_real_sources_no_test_source(self):
        for name in ['index.html','taiwan.html','international.html','today.html']:
            self.assertNotIn('測試來源',self.page(name))
        self.assertIn('來源：農業部',self.page('taiwan.html'))
        self.assertIn('來源：美國國務院',self.page('international.html'))
        self.assertIn('來源：全球之聲',self.page('today.html'))
    def test_compact_player(self):
        home=self.page('index.html')
        self.assertIn('--player-h:52px',home);self.assertIn('height:var(--player-h)',home)
        self.assertIn(':root{--player-h:44px}',home)
        self.assertIn('.player button,.player select{height:28px;min-height:28px;padding:2px 6px;font-size:11px}',home)
        self.assertIn('.player .player-main{width:32px;font-size:13px}',home)
        self.assertIn('flex-wrap:nowrap',home);self.assertIn('id="player" hidden',home)
        for cid in ['player-toggle','player-prev','player-next','player-speed','player-lang','player-stop','player-jump','player-progress']:
            self.assertIn(cid,home)
    def test_fold_share_pagination_seo(self):
        tw=self.page('taiwan.html');self.assertIn('data-expand-more',tw);self.assertIn('english-fold',tw)
        self.assertIn('share-button',tw);self.assertIn('rel="canonical"',tw)
        self.assertIn('twitter:card',tw);self.assertIn('NewsMediaOrganization',tw)
        story=sorted(self.out.glob('news-*.html'))[0].read_text()
        self.assertIn('NewsArticle',story);self.assertIn('pagination',story)
        self.assertTrue((self.out/'robots.txt').exists());self.assertTrue((self.out/'icon.svg').exists())

class LayoutFix20261225Tests(unittest.TestCase):
    """使用者 2026-12-25 逐頁版面修正紀錄的回歸測試。"""
    def setUp(self):
        self.bundle=json.loads((ROOT/'examples/preview-bundle.json').read_text())
        self.config={'siteUrl':'https://transbriefdaily.github.io/NEWS/','ga4MeasurementId':'G-ABC1234567'}
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        build_site(self.bundle,self.config,td.name);self.out=Path(td.name)
    def page(self,name): return (self.out/name).read_text()
    def test_single_subscribe_right_of_english(self):
        # 2026-12-27 使用者指示對齊初手版，取代 2026-12-25「每頁只留一個訂閱、頁首無分享」：
        # 內文訂閱鈕維持英文播放鍵右邊一顆，頁尾再加大鈕一顆（每頁共 2）；頁首改放「分享這一頁」。
        for name in ['index.html','taiwan.html','international.html','today.html','yesterday.html','support.html']:
            self.assertEqual(self.page(name).count('sub_confirmation=1'),2,name)
        for name in ['index.html','taiwan.html','international.html','today.html']:
            html=self.page(name)
            self.assertLess(html.index('data-play-all="en"'),html.index('sub_confirmation=1'),name)
            header=html[html.index('<header>'):html.index('</header>')]
            self.assertNotIn('訂閱 YouTube',header,name)
            self.assertIn('分享這一頁',header,name)
    def test_play_labels(self):
        home=self.page('index.html')
        self.assertIn('▶ 中文</button>',home);self.assertIn('▶ English</button>',home)
        for name in ['taiwan.html','international.html']:
            self.assertIn('▶ 中文七則</button>',self.page(name))
            self.assertIn('▶ English (7)</button>',self.page(name))
        today=self.page('today.html')
        self.assertIn('▶ 中文十四則</button>',today);self.assertIn('▶ English (14)</button>',today)
        for name in ['index.html','taiwan.html','today.html']:
            html=self.page(name)
            self.assertNotIn('播放中文',html);self.assertNotIn('Play in English',html)
            self.assertNotIn('播放全部',html);self.assertNotIn('英文七則',html)
    def test_card_footer_source_share_license(self):
        tw=self.page('taiwan.html')
        self.assertNotIn('>新聞頁</a>',tw)
        self.assertIn('class="source-name" href="https://',tw)
        self.assertIn('農業部 ↗</a>',tw)
        self.assertIn('text-align:right',tw)  # 授權文靠右
        self.assertIn('.share-button{font-size:13px',tw)
        # 2026-12-27 對齊初手版：列表卡片不放「分享這則」，只放單篇頁內文。
        card=tw[tw.index('<article'):tw.index('</article>')]
        self.assertLess(card.index('▶ 中文'),card.index('class="spacer"'))
        self.assertNotIn('分享這則',card)
        # 單篇頁動作列：播放靠左在前，分享與來源在右（spacer 之後）
        story=sorted(self.out.glob('news-*.html'))[0].read_text()
        scard=story[story.index('<article'):story.index('</article>')]
        self.assertLess(scard.index('▶ 中文'),scard.index('class="spacer"'))
        self.assertLess(scard.index('class="spacer"'),scard.index('分享這則'))
        self.assertLess(scard.index('分享這則'),scard.index('source-name'))
    def test_no_duplicate_subscribe_anywhere(self):
        # 2026-12-27 對齊初手版後，上限改為 2（內文一顆＋頁尾大鈕一顆），頁尾大鈕每頁恰一顆。
        for f in self.out.glob('*.html'):
            html=f.read_text()
            self.assertLessEqual(html.count('sub_confirmation=1'),2,f.name)
            self.assertEqual(html.count('class="footer-yt"'),1,f.name)

class Features20261225Tests(unittest.TestCase):
    """授權浮現＋10項版面特色（使用者 2026-12-25 全做決定）。"""
    def setUp(self):
        self.bundle=json.loads((ROOT/'examples/preview-bundle.json').read_text())
        self.config={'siteUrl':'https://transbriefdaily.github.io/NEWS/','ga4MeasurementId':'G-ABC1234567'}
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        build_site(self.bundle,self.config,td.name);self.out=Path(td.name)
    def page(self,name): return (self.out/name).read_text()
    def test_license_toggle_formal_style(self):
        # 遷移註記（2026-12-27 B1，使用者指示對齊初手版 PR #21）：取代
        # 2026-12-25 階段5「授權浮現」的絕對定位 popover 設計，改為
        # 初手版條狀面板：短標籤「授權」在原文鈕上方原地展開、再點或
        # 點別處收合、Esc 收合。保留原測試本意：授權長文不常駐、
        # 點開才展開、授權區塊位於原文鈕（來源列）上方。
        tw=self.page('taiwan.html')
        self.assertIn('class="license-label">授權</span>',tw)
        self.assertIn('class="license-note"',tw)
        self.assertIn('tabindex="0" role="button" aria-label="授權資訊" aria-expanded="false"',tw)
        self.assertIn('.license-wrap.is-open .license-note{display:block}',tw)
        self.assertIn('.license-wrap:hover .license-note{display:block}',tw)
        self.assertIn("closest('.license-note')",tw)  # 點面板本身不收合（比照初手版 app.js）
        self.assertIn("e.key==='Escape'",tw)  # Esc 收合
        self.assertIn('授權條款',tw)
        self.assertNotIn('<p class="license">授權：',tw)  # 長文不常駐
        self.assertNotIn('license-pop',tw)  # 舊 popover 已移除
        card=tw[tw.index('<article'):tw.index('</article>')]
        self.assertLess(card.index('license-note'),card.index('source-name'))
    def test_homepage_timeline_progress_shorts_path(self):
        home=self.page('index.html')
        for t in ['07:00','12:00','18:00','edition-timeline','slot current',
                  '本版 14 則 · 約 3 分鐘','read-progress-fill','shorts-strip','short-card']:
            self.assertIn(t,home)
        self.assertIn('impact-path',home)
        for step in ['<b>事件</b>','<b>傳導</b>','<b>台灣</b>']:self.assertIn(step,home)
        self.assertNotIn('class="impact-path"',self.page('taiwan.html'))
    def test_zone_chip_meter_next_read(self):
        for name in ['taiwan.html','international.html','today.html']:
            html=self.page(name)
            self.assertIn('cat-chip',html,name);self.assertIn('--cat:#',html,name)
            self.assertIn('impact-meter',html,name);self.assertIn('影響強度',html,name)
            self.assertIn('next-teaser',html,name);self.assertIn('下一則：',html,name)
            self.assertIn('data-story-id=',html,name)
        home=self.page('index.html')
        self.assertIn("localStorage.getItem('tb-read')",home)
        self.assertIn('.card.read{opacity:.58}',home)
        self.assertNotIn('/10',self.page('international.html'))  # 不寫正式分數
    def test_news_key_numbers_related(self):
        story=self.page('news-s-taiwan-3.html')  # 2027年勞動新制
        self.assertIn('key-numbers',story);self.assertIn('2027年',story)
        self.assertIn('相關新聞',story);self.assertEqual(story.count('class="related-card"'),2)
    def test_prior_layout_rules_kept(self):
        # 2026-12-27 對齊初手版：訂閱上限改 2（內文＋頁尾），頁首改為必有「分享這一頁」。
        for f in self.out.glob('*.html'):
            html=f.read_text()
            self.assertLessEqual(html.count('sub_confirmation=1'),2,f.name)
            self.assertIn('分享這一頁',html,f.name)
        self.assertIn('▶ 中文七則</button>',self.page('taiwan.html'))
        self.assertIn('▶ English (7)</button>',self.page('taiwan.html'))

class FormalAlignment20261227Tests(unittest.TestCase):
    """2026-12-27 使用者指示：英文倍率與分享／訂閱鈕對齊初手版。"""
    def setUp(self):
        self.bundle=json.loads((ROOT/'examples/preview-bundle.json').read_text())
        self.config={'siteUrl':'https://transbriefdaily.github.io/NEWS/','ga4MeasurementId':'G-ABC1234567'}
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        build_site(self.bundle,self.config,td.name);self.out=Path(td.name)
    def page(self,name): return (self.out/name).read_text()
    def test_english_rate_075(self):
        home=self.page('index.html')
        self.assertIn('rate*0.75',home);self.assertNotIn('rate*0.85',home)
    def test_header_share_every_page(self):
        for f in sorted(self.out.glob('*.html')):
            html=f.read_text();header=html[html.index('<header>'):html.index('</header>')]
            self.assertIn('class="share-button header-share"',header,f.name)
            self.assertIn('data-share-title="譯界簡報 TransBrief"',header,f.name)
            self.assertIn('分享這一頁',header,f.name)
    def test_footer_youtube_big_every_page(self):
        for f in sorted(self.out.glob('*.html')):
            html=f.read_text();footer=html[html.index('<footer>'):html.index('</footer>')]
            self.assertIn('class="footer-yt"',footer,f.name)
            self.assertIn('▶ 訂閱 YouTube 每日短片',footer,f.name)
            self.assertIn('youtube.com/@TransBriefDaily?sub_confirmation=1',footer,f.name)
            # 頁尾大鈕是社群連結第一項：在 FB/IG 圖示列之前
            self.assertLess(footer.index('footer-yt'),footer.index('social-icons'),f.name)
    def test_story_share_only_on_story_pages(self):
        for name in ['index.html','taiwan.html','international.html','today.html']:
            self.assertNotIn('分享這則',self.page(name),name)
        for f in sorted(self.out.glob('news-*.html')):
            self.assertEqual(f.read_text().count('分享這則'),1,f.name)
    def test_share_behavior_matches_formal(self):
        home=self.page('index.html')
        for t in ["err.name!=='AbortError'",'連結已複製','複製失敗，請複製網址',
                  "document.execCommand('copy')",'setTimeout(()=>{share.textContent=original;},2000)']:
            self.assertIn(t,home)

class MobileEntries20261225Tests(unittest.TestCase):
    def test_entries_three_in_row_mobile(self):
        bundle=json.loads((ROOT/'examples/preview-bundle.json').read_text())
        config={'siteUrl':'https://transbriefdaily.github.io/NEWS/','ga4MeasurementId':'G-ABC1234567'}
        with tempfile.TemporaryDirectory() as td:
            build_site(bundle,config,td);home=(Path(td)/'index.html').read_text()
        self.assertIn('.entries{display:grid;grid-template-columns:repeat(4,1fr)',home)
        self.assertIn('.entries{grid-template-columns:repeat(3,1fr);gap:7px}',home)
        self.assertIn('.entries a{font-size:13px;padding:8px 2px',home)
        for t in ['台灣區 · 7則','國際區 · 7則','今日新聞 · 14則','昨日短片']:
            self.assertIn(t,home)
