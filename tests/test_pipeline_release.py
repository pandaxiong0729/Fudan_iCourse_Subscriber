import unittest
from unittest.mock import Mock, patch

from src.api.icourse import LectureUnavailable
from src.pipeline.lecture_runner import LectureRunner


class PipelineReleaseTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.db = Mock()
        self.scheduler = Mock()
        self.runner = LectureRunner(self.client, self.db, self.scheduler, Mock(), Mock(), Mock())

    def test_first_prefetch_and_processing_skip_denied_lecture(self):
        self.client.get_sub_info.side_effect = LectureUnavailable("not released")
        self.runner.prefetch_first("course", "unreleased")
        self.assertIsNone(self.runner.run("course", "title", {"sub_id": "unreleased"}))
        self.db.get_lecture.assert_not_called()
        self.scheduler.prefetch_lecture.assert_not_called()
        self.client.get_transcript_segments.assert_not_called()

    def test_next_lecture_denial_blocks_both_prefetch_paths(self):
        self.client.get_sub_info.side_effect = [{"now": 1}, LectureUnavailable("not released")]
        self.db.get_lecture.return_value = {"transcript": "cached"}
        with patch.object(self.runner, "_ppt") as ppt, patch.object(
            self.runner, "_summarize", return_value="notes"
        ):
            result = self.runner.run("a", "title", {"sub_id": "1"}, next_info=("b", "2"))
            ppt.prefetch_and_ocr.assert_not_called()
        self.assertEqual(result, "notes")
        self.scheduler.prefetch_lecture.assert_not_called()
        self.client.get_transcript_segments.assert_not_called()

    def test_old_slide_without_current_listing_is_never_fetched(self):
        self.scheduler.image_cache.wait.return_value = ([], {})
        self.db.get_pending_ppt_pages.return_value = [{"page_num": 1, "pptimgurl": "stale"}]
        with patch("src.api.icourse._fetch_ppt_image") as fetch:
            images, _ = self.runner._ppt._collect_survivors(self.client, "a", "1")
            fetch.assert_not_called()
        self.assertEqual(images, {})
        self.db.update_ppt_page.assert_not_called()

    def test_recheck_rejects_cached_prefetch_before_ocr(self):
        self.client.get_sub_info.side_effect = LectureUnavailable("withdrawn")
        with self.assertRaises(LectureUnavailable):
            self.runner._ppt._collect_survivors(self.client, "a", "1")
        self.scheduler.image_cache.wait.assert_not_called()
