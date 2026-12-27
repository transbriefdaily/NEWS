"""Sitemap 格式迴歸測試（2026-12-27）。

背景：Search Console 送交 sitemap.xml 後回報「無法擷取／無法讀取」。
逐項查證後，現行 sitemap 在格式與伺服回應上均符合 sitemap 協定；
本測試把協定要求鎖死，避免日後改版把格式弄壞：
- 真正的 XML parser 可解析、urlset namespace 為協定規定值
- 檔頭宣告正確、無 BOM
- 每條 loc 為站內絕對網址、不重複、不得有未跳脫的 &
- 每條 lastmod 為合法 W3C 日期格式
- 固定頁面（含 impact.html、guides.html、guide-1.html、guide-2.html）不得漏列
"""

import re
import unittest
import xml.etree.ElementTree as ET

import build_site

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
W3C_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
W3C_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:\d{2})$"
)


def fixture_data():
    return {
        "updatedAt": "2026-12-27T06:13:00+08:00",
        "editionDate": "2026-12-27",
        "newsList": [{}, {}, {}],
    }


class SitemapFormat(unittest.TestCase):
    def setUp(self):
        self.xml = build_site.render_sitemap(fixture_data())
        self.root = ET.fromstring(self.xml)
        self.urls = self.root.findall(f"{NS}url")
        self.locs = [u.findtext(f"{NS}loc") for u in self.urls]
        self.lastmods = [u.findtext(f"{NS}lastmod") for u in self.urls]

    def test_well_formed_and_namespace(self):
        self.assertEqual(self.root.tag, f"{NS}urlset")
        self.assertGreater(len(self.urls), 0)

    def test_declaration_and_no_bom(self):
        self.assertTrue(
            self.xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
        )
        self.assertFalse(self.xml.encode("utf-8").startswith(b"\xef\xbb\xbf"))

    def test_loc_absolute_unique_no_raw_ampersand(self):
        for loc in self.locs:
            self.assertTrue(loc.startswith(build_site.PUBLIC_ORIGIN), loc)
            self.assertNotIn("&", loc)
            self.assertNotIn(" ", loc)
        self.assertEqual(len(self.locs), len(set(self.locs)))

    def test_loc_set_complete(self):
        expected = {
            build_site.PUBLIC_ORIGIN,
            f"{build_site.PUBLIC_ORIGIN}taiwan.html",
            f"{build_site.PUBLIC_ORIGIN}international.html",
            f"{build_site.PUBLIC_ORIGIN}today.html",
            f"{build_site.PUBLIC_ORIGIN}news-1.html",
            f"{build_site.PUBLIC_ORIGIN}news-2.html",
            f"{build_site.PUBLIC_ORIGIN}news-3.html",
            f"{build_site.PUBLIC_ORIGIN}support.html",
            f"{build_site.PUBLIC_ORIGIN}yesterday.html",
            f"{build_site.PUBLIC_ORIGIN}privacy.html",
            f"{build_site.PUBLIC_ORIGIN}impact.html",
            f"{build_site.PUBLIC_ORIGIN}guides.html",
            f"{build_site.PUBLIC_ORIGIN}guide-1.html",
            f"{build_site.PUBLIC_ORIGIN}guide-2.html",
        }
        self.assertEqual(set(self.locs), expected)

    def test_lastmod_w3c_format(self):
        for lastmod in self.lastmods:
            self.assertTrue(
                W3C_DATE.match(lastmod) or W3C_DATETIME.match(lastmod), lastmod
            )
            self.assertEqual(lastmod, "2026-12-27")


if __name__ == "__main__":
    unittest.main()
