from __future__ import annotations

import os
import unittest
import uuid

from guidezilla_annotator.single_instance import SingleInstanceGuard


@unittest.skipUnless(os.name == "nt", "Windows named mutex test")
class SingleInstanceTests(unittest.TestCase):
    def test_second_guard_is_rejected_until_first_guard_releases(self) -> None:
        mutex_name = (
            rf"Local\Taymer.AnnotationReview.Tests.{uuid.uuid4().hex}"
        )
        first = SingleInstanceGuard(mutex_name)
        second = SingleInstanceGuard(mutex_name)
        third = SingleInstanceGuard(mutex_name)

        try:
            self.assertTrue(first.acquire())
            self.assertTrue(first.acquired)
            self.assertFalse(second.acquire())
            self.assertFalse(second.acquired)
        finally:
            second.release()
            first.release()

        try:
            self.assertTrue(third.acquire())
            self.assertTrue(third.acquired)
        finally:
            third.release()


if __name__ == "__main__":
    unittest.main()
