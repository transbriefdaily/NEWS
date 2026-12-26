import json
import re
import unittest

import build_site


def load_fixture():
    with open("tests/fixtures/news14.json", encoding="utf-8") as f:
        return json.load(f)


def ld_blocks(html):
    return [json.loads(x) for x in re.findall(r'application/ld\+json">(.*?)</script>', html, re.S)]


class SeoStructuredData(unittest.TestCase):
    def setUp(self):
        self.data = load_fixture()
        self.item = self.data["newsList"][0]

    def test_story_newsarticle_fields(self):
        html = build_site.render_story(self.data, 1, self.item)
        blocks = ld_blocks(html)
        article = [b for b in blocks if b.get("@type") == "NewsArticle"]
        self.assertEqual(len(article), 1)
        a = article[0]
        self.assertEqual(a["headline"], self.item["title"]["zh"])
        self.assertEqual(a["datePublished"], self.item["source"]["publishedAt"])
        self.assertEqual(a["dateModified"], self.item["source"]["accessedAt"])
        self.assertEqual(a["image"], ["https://transbriefdaily.github.io/NEWS/assets/images/share-1200x630.jpg"])
        self.assertEqual(a["author"]["@type"], "Organization")
        self.assertEqual(a["author"]["name"], "譯界簡報 TransBrief")
        self.assertEqual(
            a["publisher"]["logo"]["url"],
            "https://transbriefdaily.github.io/NEWS/assets/images/icon-128.webp",
        )
        self.assertIn('property="og:type" content="article"', html)

    def test_organization_logo_and_zone_og_type(self):
        html = build_site.render_zone(self.data, "taiwan")
        blocks = ld_blocks(html)
        org = [b for b in blocks if b.get("@type") == "NewsMediaOrganization"]
        self.assertEqual(len(org), 1)
        self.assertEqual(
            org[0]["logo"],
            "https://transbriefdaily.github.io/NEWS/assets/images/icon-128.webp",
        )
        self.assertIn('property="og:type" content="website"', html)

    def test_home_meta_and_sitemap(self):
        html = build_site.render_home(self.data)
        self.assertIn('name="description"', html)
        self.assertIn('property="og:image"', html)
        self.assertIn('name="twitter:card" content="summary_large_image"', html)
        sitemap = build_site.render_sitemap(self.data)
        for path in ["taiwan.html", "international.html", "today.html",
                     "news-1.html", "news-14.html", "support.html",
                     "yesterday.html", "privacy.html"]:
            self.assertIn(f"https://transbriefdaily.github.io/NEWS/{path}", sitemap)


if __name__ == "__main__":
    unittest.main()
