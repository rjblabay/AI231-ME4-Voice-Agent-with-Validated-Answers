import unittest
from app.audio.playback_queue import PlaybackQueue


class PlaybackQueueTests(unittest.TestCase):
    def test_cancel_discards_queue_and_rejects_late_audio(self):
        for already_taken in (0, 1, 2):
            with self.subTest(already_taken=already_taken):
                queue = PlaybackQueue()
                old = queue.start()
                for value in (b"a", b"b", b"c"):
                    self.assertTrue(queue.enqueue(old, value))
                for _ in range(already_taken):
                    self.assertIsNotNone(queue.take())
                self.assertEqual(queue.cancel(old), 3 - already_taken)
                self.assertIsNone(queue.take())
                self.assertFalse(queue.enqueue(old, b"late"))
                new = queue.start()
                self.assertEqual(queue.cancel(old), 0)
                self.assertTrue(queue.enqueue(new, b"new"))
                self.assertEqual(queue.take().data, b"new")
                self.assertEqual(queue.rejected_stale, 1)

    def test_bounded_queue_and_normal_finish(self):
        queue = PlaybackQueue(max_chunks=1)
        current = queue.start()
        self.assertTrue(queue.enqueue(current, b"audio"))
        with self.assertRaises(BufferError):
            queue.enqueue(current, b"overflow")
        with self.assertRaises(RuntimeError):
            queue.finish(current)
        queue.take()
        queue.finish(current)
        self.assertFalse(queue.enqueue(current, b"late"))
        self.assertNotEqual(queue.start(), current)

    def test_start_and_validation(self):
        with self.assertRaises(ValueError):
            PlaybackQueue(0)
        queue = PlaybackQueue()
        self.assertFalse(queue.enqueue(None, b"audio"))
        with self.assertRaises(ValueError):
            queue.finish(None)
        current = queue.start()
        with self.assertRaises(RuntimeError):
            queue.start()
        with self.assertRaises(ValueError):
            queue.enqueue(current, b"")
        self.assertEqual(queue.cancel(current), 0)
        self.assertEqual(queue.cancel(current), 0)


if __name__ == "__main__":
    unittest.main()
