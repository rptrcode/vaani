"""Unit tests for vaani.core.rss_feeds."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from vaani.core import rss_feeds as news  # noqa: E402


SAMPLE_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Science News Explores</title>
    <item>
      <title>Robots &amp; Bees: Tiny Flyers Pollinate Flowers</title>
      <link>https://www.snexplores.org/article/robot-bees</link>
      <description>&lt;p&gt;Engineers built tiny flying robots inspired by bumblebees. They can hover for minutes! The post Robots appeared first on Science News Explores.&lt;/p&gt;</description>
    </item>
    <item>
      <title>Why Do Octopuses Have Three Hearts?</title>
      <link>https://www.snexplores.org/article/octopus-hearts</link>
      <description><![CDATA[<p>Two hearts pump blood to the gills, and one pumps blood to the rest of the body. Read more</p>]]></description>
    </item>
    <item>
      <title>Mars Rover Finds Ancient Ripple Marks</title>
      <link>https://www.snexplores.org/article/mars-ripples</link>
      <description>NASA's rover spotted wave-like patterns in rocks left by an ancient lake. Continue reading...</description>
    </item>
  </channel>
</rss>
"""

SAMPLE_ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Kids Space Feed</title>
  <entry>
    <title>Comets &lt;em&gt;Glow&lt;/em&gt; Near the Sun</title>
    <link href="https://example.org/comets" />
    <summary>Ice inside a comet turns straight into gas when it gets warm.</summary>
  </entry>
</feed>
"""


class TestRSSFeeds(unittest.TestCase):
    def test_clean_text_for_tts(self) -> None:
        raw = (
            "<p>Stars &amp; Planets — visit https://example.com! "
            "The post Stars appeared first on Science News Explores.</p>"
        )
        cleaned = news.clean_text_for_tts(raw)
        self.assertEqual(cleaned, "Stars and Planets, visit")
        self.assertNotIn("<", cleaned)
        self.assertNotIn(">", cleaned)
        self.assertNotIn("&", cleaned)

    def test_parse_rss_feed(self) -> None:
        items = news.parse_feed_xml(SAMPLE_RSS, source_url="https://www.snexplores.org/feed")
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].title, "Robots and Bees: Tiny Flyers Pollinate Flowers")
        self.assertNotIn("appeared first on", items[0].summary)
        self.assertNotIn("Read more", items[1].summary)
        self.assertNotIn("Continue reading", items[2].summary)

    def test_parse_atom_feed(self) -> None:
        items = news.parse_feed_xml(SAMPLE_ATOM, source_url="https://example.org/atom")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Comets Glow Near the Sun")
        self.assertEqual(items[0].link, "https://example.org/comets")

    def test_filters_boilerplate_and_uses_content_encoded_abstract(self) -> None:
        rss = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
          <channel>
            <title>Science Journal for Kids and Teens</title>
            <item>
              <title>What microorganisms live inside wood?</title>
              <link>https://www.sciencejournalforkids.org/articles/wood/</link>
              <description>+ Audio version of article + Curated links to trees biodiversity activities</description>
            </item>
            <item>
              <title>What clues does an asteroid hold?</title>
              <link>https://www.sciencejournalforkids.org/articles/asteroid/</link>
              <description>+ Audio version of article + Curated links to space activities</description>
              <content:encoded><![CDATA[<p>Abstract Have you ever wondered what is inside an asteroid? NASA brought back rock samples from Bennu.</p>]]></content:encoded>
            </item>
            <item>
              <title>APOD: 2026 December 5</title>
              <link>https://science.nasa.gov/apod/</link>
              <description>Today's APOD Archive Submissions Index Search Calendar RSS Education About Discuss APOD</description>
            </item>
          </channel>
        </rss>
        """
        items = news.parse_feed_xml(rss)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "What clues does an asteroid hold?")
        self.assertEqual(
            items[0].summary,
            "Have you ever wondered what is inside an asteroid? NASA brought back rock samples from Bennu.",
        )

    def test_history_prioritizes_unseen_stories(self) -> None:
        items = news.parse_feed_xml(SAMPLE_RSS)
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"

            with mock.patch.object(news, "fetch_feed", return_value=items):
                first_run = news.gather_news(
                    feeds=["https://example.org/rss"],
                    stories_count=2,
                    history_path=history_file,
                )
                second_run = news.gather_news(
                    feeds=["https://example.org/rss"],
                    stories_count=2,
                    history_path=history_file,
                )

            self.assertEqual(first_run["status"], "ok")
            self.assertEqual(len(first_run["titles"]), 2)
            self.assertEqual(
                second_run["titles"][0],
                "Mars Rover Finds Ancient Ripple Marks",
            )

    def test_format_briefing_respects_max_chars(self) -> None:
        items = news.parse_feed_xml(SAMPLE_RSS)
        briefing = news.format_briefing(items, max_chars=350)
        self.assertLessEqual(len(briefing), 350)
        self.assertIn("Here is your kids science news.", briefing)

    def test_announcement_pool_rotates_each_run(self) -> None:
        items = news.parse_feed_xml(SAMPLE_RSS)
        pool = ["Message One!", "Message Two!", "Message Three!"]
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            with mock.patch.object(news, "fetch_feed", return_value=items):
                r1 = news.gather_news(
                    feeds=["https://example.org/rss"],
                    stories_count=1,
                    history_path=history_file,
                    announcement_pool=pool,
                    announcement_mode="rotate",
                )
                r2 = news.gather_news(
                    feeds=["https://example.org/rss"],
                    stories_count=1,
                    history_path=history_file,
                    announcement_pool=pool,
                    announcement_mode="rotate",
                )
                r3 = news.gather_news(
                    feeds=["https://example.org/rss"],
                    stories_count=1,
                    history_path=history_file,
                    announcement_pool=pool,
                    announcement_mode="rotate",
                )
                r4 = news.gather_news(
                    feeds=["https://example.org/rss"],
                    stories_count=1,
                    history_path=history_file,
                    announcement_pool=pool,
                    announcement_mode="rotate",
                )

            self.assertEqual(r1["announcement"], "Message One!")
            self.assertEqual(r2["announcement"], "Message Two!")
            self.assertEqual(r3["announcement"], "Message Three!")
            self.assertEqual(r4["announcement"], "Message One!")
            self.assertGreaterEqual(r1["announcement_delay_seconds"], 5)

    def test_announcement_pool_random_avoids_immediate_repeat(self) -> None:
        items = news.parse_feed_xml(SAMPLE_RSS)
        pool = ["Alpha!", "Beta!"]
        with tempfile.TemporaryDirectory() as tmpdir:
            history_file = Path(tmpdir) / "history.json"
            with mock.patch.object(news, "fetch_feed", return_value=items):
                r1 = news.gather_news(
                    feeds=["https://example.org/rss"],
                    stories_count=1,
                    history_path=history_file,
                    announcement_pool=pool,
                    announcement_mode="random",
                )
                r2 = news.gather_news(
                    feeds=["https://example.org/rss"],
                    stories_count=1,
                    history_path=history_file,
                    announcement_pool=pool,
                    announcement_mode="random",
                )
            self.assertNotEqual(r1["announcement"], r2["announcement"])

    def test_fallback_when_all_feeds_fail(self) -> None:
        with mock.patch.object(
            news, "fetch_feed", side_effect=OSError("network unreachable")
        ):
            result = news.gather_news(feeds=["https://example.org/broken"])
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["story_count"], 0)
        self.assertEqual(result["message"], news.FALLBACK_MESSAGE)


if __name__ == "__main__":
    unittest.main()
