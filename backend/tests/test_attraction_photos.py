"""景点配图回归，不需要真实密钥。"""
import unittest
from unittest.mock import patch
from app.services import attraction_photos as photos, photo_ranking as vision
from app.config import ECNU_API


class PhotoTests(unittest.TestCase):
    def setUp(self):
        self.source = "https://aos-comment.amap.com/fixture.jpg"
        self.poi = dict(id="site", name="博物馆(中心馆)", type="科教文化服务;博物馆;博物馆", cityname="测试市", location="120,30",
                        photos=[{"url": self.source, "title": "主建筑全景"}])
        self.fallback = "https://images.unsplash.com/photo-new"
        self.photo = dict(url=self.fallback, profile_url="https://unsplash.com/@artist",
                          photographer="Artist", description="museum")
        patcher = patch.object(photos, "_matching_places", return_value=[(5, self.poi)])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exhibit_and_unverified_fallback_do_not_become_covers(self):
        with patch.object(photos, "rank_amap_photos", return_value=((), "City Museum")), patch.object(
            photos, "get_unsplash_service"
        ) as unsplash, patch.object(photos, "rank_unsplash_photos", return_value=()) as verify, patch.object(
            photos, "_site_photos", return_value=()
        ), patch.object(photos, "rank_entrances", return_value=()):
            unsplash.return_value.search_photos.return_value = [self.photo]
            self.assertFalse(photos.select_attraction_photos("测试市", "博物馆").urls)
            self.assertEqual(verify.call_args.args[1], self.poi["name"])
            verify.return_value = (self.fallback,)
            cover = photos.select_attraction_photos("测试市", "博物馆")
            self.assertEqual(cover.urls, (self.fallback,))
            self.assertEqual(cover.credit.photographer, "Artist")

    def test_branch_must_match(self):
        self.assertEqual(photos._match_score(self.poi, "测试", "博物馆东馆"), 0)
        self.assertEqual(photos._match_score(self.poi, "测试", "博物馆（中心馆）"), 5)

    @patch.dict("os.environ", LLM_BASE_URL=ECNU_API, LLM_API_KEY="test")
    def test_verified_main_entrance_is_last_choice_for_museum(self):
        with patch.object(vision.requests, "post") as post:
            post.return_value.json.return_value = {"choices": [{"message": {"content": '{"featured":[2]}'}}]}
            imgs = ((self.source, ""), (self.source+"?gate", ""))
            self.assertEqual(vision.rank_entrances("测试", "历史博物馆", imgs), (self.source+"?gate",))
            self.assertEqual(vision.rank_entrances("测试", "中心街", imgs), ())
            post.assert_called_once()

    @patch.dict("os.environ", LLM_BASE_URL=ECNU_API, LLM_API_KEY="test")
    def test_museum_side_view_rejected_even_when_featured(self):
        with patch.object(vision.requests, "post") as post:
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": '{"featured":[1,2],"facades":[2],"query":"City Museum"}'}}]
            }
            selected, query = vision.rank_amap_photos("测试", "博物馆", (
                (self.source, "展览"), (self.source+"?front", "外观")))
        self.assertEqual(selected, (self.source+"?front",))
        self.assertEqual(query, "City Museum")

    def test_museum_checks_both_sources_even_when_primary_record_has_photos(self):
        with patch.object(photos, "rank_amap_photos", return_value=((self.source,), "City Museum")), patch.object(
            photos, "_unsplash_selection", return_value=photos.PhotoSelection((self.fallback,), "unsplash")
        ) as fallback:
            selection = photos.select_attraction_photos("测试", "博物馆")
            fallback.assert_called_once_with("测试", "博物馆(中心馆)", "City Museum")
            self.assertEqual(selection.urls, (self.fallback,))

    def test_only_confirmed_children_in_secondary_search(self):
        child = dict(self.poi, id="gate", parent="site", name="正门")
        foreign = dict(child, id="neighbour", parent="other", photos=[{"url": self.source+"?unrelated"}])
        carpark = dict(child, id="parking", name="停车场", photos=[{"url": self.source+"?parking"}])
        with patch.object(photos, "nearby_places", return_value=[child, foreign, carpark]):
            self.assertEqual([url for url, _ in photos._site_photos("测试", self.poi, set())], [self.source])

    @patch.dict("os.environ", LLM_BASE_URL=ECNU_API, LLM_API_KEY="test")
    def test_failed_visual_call_does_not_use_caption_or_unapproved_images(self):
        with patch.object(vision, "_rank", side_effect=vision.PhotoRankingUnavailable):
            self.assertEqual(vision.rank_amap_photos("测试", "博物馆", ((self.source, "正面全景"),)), ((), ""))
        with patch.object(vision.requests, "post") as post:
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": '{"featured":[2,2,0,true,10],"facades":[1,2],"related":[1]}'}}]
            }
            chosen, _ = vision.rank_amap_photos("测试", "博物馆",
                                                 ((self.source, ""), (self.source+"?outside", "")))
            self.assertEqual(chosen, (self.source+"?outside",))

    def test_visual_image_reader_limits_sources(self):
        with patch.object(vision.requests, "get") as request:
            for url in ("https://images.unsplash.com.other.test/fake", "http://example.org/fake",
                        "https://other.test@images.unsplash.com/invalid"):
                self.assertIsNone(vision._image_input((url, "")))
            request.assert_not_called()
