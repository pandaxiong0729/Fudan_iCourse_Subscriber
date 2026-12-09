import unittest
from unittest.mock import Mock

from requests.exceptions import ConnectionError

from src.api.icourse import ICourseClient, LectureUnavailable


def response(body, status=200):
    result = Mock(status_code=status)
    result.json.return_value = body
    return result


class LectureReleaseTests(unittest.TestCase):
    def setUp(self):
        self.vpn = Mock()
        self.client = ICourseClient(self.vpn)
        self.client._sign_video_url = Mock(return_value="authorized-stream")

    def test_denial_stops_each_resource_entry_point(self):
        self.vpn.get.return_value = response({
            "code": 7001, "data": {"video_list": {"1": {"preview_url": "test.mp4"}}}
        })
        for operation in (
            lambda: self.client.get_ppt_list("course", "lecture"),
            lambda: self.client.get_transcript_segments("course", "lecture"),
            lambda: self.client.get_transcript("course", "lecture"),
            lambda: self.client.download_video("course", "lecture", "unused"),
        ):
            with self.assertRaises(LectureUnavailable):
                operation()
        self.assertIsNone(self.client.get_video_url("course", "lecture"))
        self.assertIsNone(self.client.get_stream_params("course", "lecture"))
        self.assertEqual(self.vpn.get.call_count, 6)
        for call in self.vpn.get.call_args_list:
            self.assertTrue(call.args[0].endswith("/get-sub-info"))
            self.assertEqual(call.kwargs["params"], {"course_id": "course", "sub_id": "lecture"})
        self.client._sign_video_url.assert_not_called()

    def test_unconfirmed_response_stops_playback(self):
        for body in (None, [], {}, {"code": False, "data": {"now": 1}},
                     {"code": 0, "data": {}}, {"code": 0, "data": "invalid"}):
            with self.subTest(body=body):
                self.vpn.get.return_value = response(body)
                self.assertIsNone(self.client.get_video_url("course", "lecture"))
        self.vpn.get.return_value = response({"code": 0, "data": {"now": 1}}, status=302)
        self.assertIsNone(self.client.get_video_url("course", "lecture"))
        self.vpn.get.return_value.json.side_effect = ValueError("invalid JSON")
        self.vpn.get.return_value.status_code = 200
        self.assertIsNone(self.client.get_video_url("course", "lecture"))
        self.vpn.get.side_effect = ConnectionError()
        self.assertIsNone(self.client.get_video_url("course", "lecture"))
        self.client._sign_video_url.assert_not_called()
        self.assertTrue(all(c.args[0].endswith("/get-sub-info") for c in self.vpn.get.call_args_list))

    def test_only_official_playback_fields_are_used(self):
        media = "https://example.invalid/released.mp4"
        for info in ({"video_list": {"screen": {"preview_url": media}}}, {"playurl": {"0": media}}):
            with self.subTest(info=info):
                self.vpn.get.return_value = response({"code": 0, "data": info})
                self.assertEqual(self.client.get_video_url("course", "lecture"), "authorized-stream")
                self.client._sign_video_url.assert_called_with(media, now=None)
        self.client._sign_video_url.reset_mock()
        self.vpn.get.reset_mock()
        self.vpn.get.return_value = response({"code": 0, "data": {"content": {"playback": {"url": media}}}})
        self.assertIsNone(self.client.get_video_url("course", "lecture"))
        self.vpn.get.assert_called_once()
        self.client._sign_video_url.assert_not_called()

    def test_released_resource_can_be_read_and_later_denial_is_honored(self):
        self.vpn.get.side_effect = [
            response({"code": 0, "data": {"now": 1}}),
            response({"code": 0, "list": [{"all_content": [{"BeginSec": 3, "Text": "hello"}]}]}),
            response({"code": 7001, "data": {"now": 2}}),
        ]
        self.assertEqual(self.client.get_transcript("course", "lecture"), "hello")
        with self.assertRaises(LectureUnavailable):
            self.client.get_ppt_list("course", "lecture")
        self.assertEqual(self.vpn.get.call_count, 3)
