"""Run with python -m unittest discover -s tests."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from engrave import engrave


EXERCISE = Path(__file__).resolve().parents[1] / "examples" / "exercise.musicxml"
SINGLE_STAFF = """<score-partwise version="4.0">
 <part-list><score-part id="P1"><part-name>Keys</part-name></score-part></part-list>
 <part id="P1">
  <measure number="1">
   <attributes>
    <divisions>1</divisions>
    <time><beats>4</beats><beat-type>4</beat-type></time>
    <clef><sign>G</sign><line>2</line></clef>
   </attributes>
   <direction><sound tempo="60"/></direction>
   <note><pitch><step>C</step><octave>4</octave></pitch>
    <duration>1</duration><tie type="start"/><type>quarter</type>
    <notations><tied type="start"/></notations></note>
   <note><pitch><step>C</step><octave>4</octave></pitch>
    <duration>1</duration><tie type="stop"/><type>quarter</type>
    <notations><tied type="stop"/></notations></note>
   <note><pitch><step>D</step><octave>4</octave></pitch>
    <duration>1</duration><type>quarter</type></note>
   <note><rest/><duration>1</duration><type>quarter</type></note>
   <barline location="right"><repeat direction="backward"/></barline>
  </measure>
 </part>
</score-partwise>"""


class EngraveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def convert(self, path):
        manifest = engrave(path, self.root / "out")
        return json.loads(manifest.read_text(encoding="utf-8"))

    def test_exercise_and_tiles(self):
        score = self.convert(EXERCISE)
        self.assertEqual(score["end_time"], 20)
        self.assertGreater(len(score["tiles"]), 1)
        x = 0
        for tile in score["tiles"]:
            self.assertEqual(tile["x_px"], x)
            image = self.root / "out" / tile["image"]
            raw = image.read_bytes()
            self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", raw[16:24]),
                             (tile["width_px"], score["height_px"]))
            x += tile["width_px"]
        self.assertEqual(x, score["width_px"])

        events = score["events"]
        self.assertEqual(len(events), 86)
        self.assertTrue(all(0 <= e["x_px"] < x and 0 <= e["y_px"] < score["height_px"]
                            for e in events))
        self.assertEqual([e["midi"] for e in events if e["time"] == 17.5],
                         [48, 55, 60, 64, 67, 72])
        left, right, second = events[:3]
        self.assertEqual((left["voice"], right["voice"]), ("left", "right"))
        self.assertEqual(left["x_px"], right["x_px"])
        self.assertGreater(left["y_px"], right["y_px"])
        self.assertAlmostEqual(right["y_px"] - second["y_px"], score["staff_space_px"] / 2)

    def test_single_staff_tie_rest_and_repeat(self):
        source = self.root / "study.xml"
        source.write_text(SINGLE_STAFF, encoding="utf-8")
        score = self.convert(source)
        self.assertEqual(score["end_time"], 4)
        self.assertEqual([(e["midi"], e["time"], e["duration"]) for e in score["events"]],
                         [(60, 0, 2), (62, 2, 1)])

    def test_compressed_score(self):
        source = self.root / "study.mxl"
        with ZipFile(source, "w") as archive:
            archive.writestr("META-INF/container.xml",
                             '<container><rootfiles><rootfile full-path="score.xml"/>'
                             '</rootfiles></container>')
            archive.writestr("score.xml", SINGLE_STAFF)
        self.assertEqual(len(self.convert(source)["events"]), 2)

    def test_tempo_change_inside_a_bar(self):
        source = self.root / "tempo.xml"
        xml = SINGLE_STAFF.replace(
            "<note><pitch><step>D",
            '<direction><sound tempo="120"/></direction><note><pitch><step>D',
        )
        source.write_text(xml, encoding="utf-8")
        score = self.convert(source)
        self.assertEqual(score["end_time"], 3)
        self.assertEqual(score["events"][1]["time"], 2)
        self.assertEqual(score["events"][1]["duration"], 0.5)

    def test_no_notes(self):
        source = self.root / "empty.musicxml"
        source.write_text("<score-partwise/>", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "no pitched notes"):
            self.convert(source)

    def test_malformed_input(self):
        source = self.root / "bad.musicxml"
        source.write_text("<score-partwise>", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Invalid XML"):
            self.convert(source)
