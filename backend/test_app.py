import unittest
from app import choose_clips, srt_time


class ProcessingHelpersTest(unittest.TestCase):
    def test_srt_timestamp(self):
        self.assertEqual(srt_time(61.234), "00:01:01,234")

    def test_clips_rank_speech_windows_and_avoid_overlap(self):
        segments = []
        for second in range(0, 180, 5):
            text = "This is a complete sentence."
            if 55 <= second < 95:
                text = "Wow, this important tip is amazing!"
            segments.append({"start": float(second), "end": float(second + 3), "text": text})
        clips = choose_clips(segments, 30, 180)
        self.assertTrue(clips)
        self.assertLessEqual(len(clips), 5)
        for clip in clips:
            self.assertLessEqual(clip["end"] - clip["start"], 30.001)

    def test_no_segments_returns_no_clips(self):
        self.assertEqual(choose_clips([], 30, 100), [])


if __name__ == "__main__":
    unittest.main()
