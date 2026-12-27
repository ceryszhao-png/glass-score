from pathlib import Path
import tempfile
import unittest

from glass_score import find_blender, output_folder


class EntryTests(unittest.TestCase):
    def test_existing_work_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            src = Path(root) / "My score.musicxml"
            first = output_folder(None, src)
            (first / "score.blend").write_bytes(b"editable")
            self.assertNotEqual(first, output_folder(None, src))
            with self.assertRaises(ValueError):
                output_folder(first, src)
            self.assertEqual((first / "score.blend").read_bytes(), b"editable")

    def test_explicit_blender_cannot_silently_fall_back(self):
        with self.assertRaises(ValueError):
            find_blender("/missing/blender-9999")
