"""日本氣象廳 JMA 防災 XML feed 解析測試（2026-12-28 擴池第三批）。

授權：Public Data License 1.0（綠燈）；三個使用條件落進解析器並由
本測試鎖住：①標題一律冠「日本氣象廳發布：」（只轉述、不自發）；
②只走官方 XML feed（候選網址必須是 data.jma.go.jp 主機，異主機
被來源白名單擋下）；③日文原文保留供編輯端翻譯。
篩選：例行降灰予報、48 小時前舊電文、無重大關鍵字者不進候選池；
同標題重發只留最新一則。不連網（fixture 內嵌）。
"""
import datetime as dt
import unittest

import update_news as un

SOURCE = {"id": "jma", "name": "日本氣象廳", "category": "science",
          "region": "JP", "continent": "Asia",
          "url": "https://www.data.jma.go.jp/developer/xml/feed/extra_l.xml",
          "fetch": "jma_feed"}
NOW = dt.datetime(2026, 12, 28, 12, 0, tzinfo=un.TZ_TPE)
DATA = "https://www.data.jma.go.jp/developer/xml/data"


def _entry(title, updated, content, url):
    return (
        f"<entry><title>{title}</title>"
        f"<id>{url}</id><updated>{updated}</updated>"
        f"<author><name>札幌管区気象台</name></author>"
        f'<link type="application/xml" href="{url}"/>'
        f'<content type="text">{content}</content></entry>'
    )


FEED = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<feed xmlns="http://www.w3.org/2005/Atom" lang="ja">'
    "<title>長期（随時）</title>"
    # 大雪特別警報（新）＋同標題舊一則：只留最新。
    + _entry("気象特別警報・警報・注意報", "2026-12-28T02:00:00Z",
             "【北海道地方気象特別警報・警報・注意報】北海道地方では、大雪特別警報を発表しました。",
             f"{DATA}/20261228110000_0_VPWW50_011000.xml")
    + _entry("気象特別警報・警報・注意報", "2026-12-27T20:00:00Z",
             "【北海道地方気象特別警報・警報・注意報】北海道地方では、大雪特別警報を発表しました。",
             f"{DATA}/20261228050000_0_VPWW50_011000.xml")
    # 地震情報：保留。
    + _entry("震源・震度に関する情報", "2026-12-28T01:00:00Z",
             "【震源・震度情報】２８日１０時００分ころ、地震がありました。震源地は北海道東方沖で、震源の深さは約５０ｋｍ、地震の規模はＭ６．０と推定されます。",
             f"{DATA}/20261228100000_0_VXSE53_010000.xml")
    # 例行降灰予報：標題規則排除（即使內文提到火山）。
    + _entry("降灰予報（定時）", "2026-12-28T02:30:00Z",
             "【火山名 桜島 降灰予報（定時）】桜島では、噴火により降灰が予想されます。",
             f"{DATA}/20261228113000_0_VFVO52_460000.xml")
    # 超過 48 小時的大雪電文：時間窗排除。
    + _entry("気象警報・注意報", "2026-12-25T00:00:00Z",
             "【石狩・空知・後志地方気象警報・注意報】大雪警報を発表しました。",
             f"{DATA}/20261225090000_0_VPWW54_012000.xml")
    # 無重大關鍵字的一般概況：關鍵字門檻排除。
    + _entry("天気概況", "2026-12-28T02:00:00Z",
             "【天気概況】北海道地方は、冬型の気圧配置となっています。",
             f"{DATA}/20261228110000_0_VPFD51_011000.xml")
    # 連結主機不在白名單：來源主機門檻排除。
    + _entry("気象特別警報・警報・注意報", "2026-12-28T02:00:00Z",
             "【九州地方気象特別警報・警報・注意報】大雪特別警報を発表しました。",
             "https://example.com/fake.xml")
    + "</feed>"
)


class JmaFeedParseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = un.parse_jma_feed(SOURCE, FEED, max_items=5, now=NOW)

    def test_only_major_recent_items_kept(self):
        self.assertEqual(len(self.items), 2)

    def test_relay_framing_prefix(self):
        # 條件①：只能轉述——每則標題都冠上發布機關。
        for item in self.items:
            self.assertTrue(item["title"].startswith("日本氣象廳發布："),
                            item["title"])

    def test_dedupe_same_headline_keeps_newest(self):
        snow = [i for i in self.items if "北海道地方" in i["title"]]
        self.assertEqual(len(snow), 1)
        self.assertIn("20261228110000", snow[0]["url"])

    def test_quake_entry_kept_with_japanese_material(self):
        quake = [i for i in self.items if "震源・震度情報" in i["title"]]
        self.assertEqual(len(quake), 1)
        # 條件③：日文原文保留在 description 供編輯端翻譯。
        self.assertIn("Ｍ６．０", quake[0]["description"])
        self.assertEqual(quake[0]["sourceId"], "jma")
        self.assertEqual(quake[0]["region"], "JP")

    def test_sorted_newest_first(self):
        stamps = [i["publishedAt"] for i in self.items]
        self.assertEqual(stamps, sorted(stamps, reverse=True))

    def test_feed_urls_are_long_versions(self):
        # 條件②：只走官方 XML feed；長期版含數日資料可回補。
        self.assertIn("extra_l.xml", un.JMA_FEED_URLS[0])
        self.assertIn("eqvol_l.xml", un.JMA_FEED_URLS[1])
        for url in un.JMA_FEED_URLS:
            self.assertTrue(url.startswith("https://www.data.jma.go.jp/"))

    def test_broken_xml_returns_empty(self):
        self.assertEqual(un.parse_jma_feed(SOURCE, "<feed><oops", now=NOW), [])


if __name__ == "__main__":
    unittest.main()
