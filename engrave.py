"""Convert one written pass of a MusicXML score to a tiled, timed scroll."""

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import resvg_py
import verovio
from defusedxml.ElementTree import fromstring


MAX_XML = 32 * 1024 * 1024
TILE_WIDTH = 4096
UNIT = 9  # Verovio units per half staff space
PX_PER_UNIT = 2
SVG = "{http://www.w3.org/2000/svg}"


def _read_score(path):
    """Parse the score in memory. Never extract archive members to disk."""
    if path.suffix.lower() == ".mxl":
        try:
            with ZipFile(path) as archive:
                def read_member(name):
                    if archive.getinfo(name).file_size > MAX_XML:
                        raise ValueError("MusicXML document exceeds 32 MiB")
                    return fromstring(archive.read(name))

                container = read_member("META-INF/container.xml")
                source = container.find(".//{*}rootfile")
                if source is None:
                    raise ValueError("No MusicXML rootfile in .mxl container")
                root = read_member(source.attrib["full-path"])
        except (KeyError, BadZipFile) as exc:
            raise ValueError("Invalid MusicXML archive") from exc
    else:
        if path.stat().st_size > MAX_XML:
            raise ValueError("MusicXML document exceeds 32 MiB")
        root = fromstring(path.read_bytes())

    # Some exporters use a default namespace. Verovio expects bare MusicXML tags.
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    if root.tag != "score-partwise":
        raise ValueError("Expected a score-partwise MusicXML file")
    if not root.findall("./part/measure/note/pitch"):
        raise ValueError("The score contains no pitched notes")
    return ET.tostring(root, encoding="unicode")


def _noteheads(page):
    """Read the actual glyph box. Stems, dots and accidentals have their own boxes."""
    result = {}
    margin = page.find(f"{SVG}g[@class='page-margin']")
    if margin is None:
        raise ValueError("Missing Verovio page transform")
    x0, y0 = map(float, re.findall(r"[-0-9.]+", margin.get("transform", "")))
    for staff in page.iterfind(f".//{SVG}g[@class='staff']"):
        number = staff.get("data-n")
        if number not in ("1", "2"):
            raise ValueError("Choose a score with one or two staves")
        for note in staff.iterfind(f".//{SVG}g[@class='note']"):
            box = note.find(f"{SVG}g[@class='note bounding-box']/{SVG}rect")
            if box is None or note.find(f"{SVG}g[@class='notehead']") is None:
                continue
            x = x0 + float(box.attrib["x"]) + float(box.attrib["width"]) / 2
            y = y0 + float(box.attrib["y"]) + float(box.attrib["height"]) / 2
            result[note.attrib["id"]] = {
                "voice": "right" if number == "1" else "left",
                "x_px": x * PX_PER_UNIT / 10,
                "y_px": y * PX_PER_UNIT / 10,
            }
    return result


def _apply_tempos(mei, clock):
    """Place tempo changes on beats, including markings inside a measure."""
    starts = {t["measureOn"]: t["qstamp"] for t in clock if "measureOn" in t}
    changes = {}
    beat = 1.0  # MEI tstamp counts beats from 1, Verovio qstamp counts quarters from 0.
    for item in mei.iter():
        if item.tag.endswith("}meterSig") and item.get("unit"):
            beat = 4 / float(item.get("unit"))
        if not item.tag.endswith("}measure"):
            continue
        start = starts.get(item.get("{http://www.w3.org/XML/1998/namespace}id"))
        if start is None:
            continue
        for mark in item.iterfind("./{*}tempo"):
            if mark.get("midi.bpm"):
                bpm = float(mark.get("midi.bpm"))
            elif mark.get("mm") and mark.get("mm.unit"):
                dots = int(mark.get("mm.dots", 0))
                bpm = float(mark.get("mm")) * 4 / float(mark.get("mm.unit")) * (2 - 2 ** -dots)
            else:
                continue
            quarter = start + (float(mark.get("tstamp", 1)) - 1) * beat
            if bpm > 0:
                changes[quarter] = bpm
    if not changes:
        return

    # Integrate quarter-note time. Verovio's built-in millisecond map can
    # otherwise move the last tempo change in a bar to its first beat.
    pending = sorted(changes.items(), reverse=True)
    bpm, anchor, seconds = 120, 0, 0
    for tick in clock:
        while pending and pending[-1][0] <= tick["qstamp"]:
            q, next_bpm = pending.pop()
            seconds += (q - anchor) * 60 / bpm
            anchor, bpm = q, next_bpm
        tick["tstamp"] = (seconds + (tick["qstamp"] - anchor) * 60 / bpm) * 1000


def _timing(toolkit, heads):
    # A tie has two visible heads but a single attack; a slur still has two.
    mei = fromstring(toolkit.getMEI())
    ties = {
        tie.get("startid")[1:]: tie.get("endid")[1:]
        for tie in mei.iterfind(".//{*}tie")
        if tie.get("startid") and tie.get("endid")
    }
    continuations = set(ties.values())
    clock = toolkit.renderToTimemap({"includeRests": True, "includeMeasures": True})
    _apply_tempos(mei, clock)
    on, off = {}, {}
    for tick in clock:
        for field, times in (("on", on), ("off", off)):
            for key in tick.get(field, []):
                times[key] = round(tick["tstamp"] / 1000, 6)

    events = []
    for key, head in heads.items():
        if key in continuations or key not in on:
            continue
        tail = key
        while tail in ties and on.get(ties[tail], -1) > on[tail]:
            tail = ties[tail]
        duration = off.get(tail, 0) - on[key]
        if duration <= 0:  # e.g. untimed grace notes
            continue
        pitch = toolkit.getMIDIValuesForElement(key)["pitch"]
        events.append(dict(head, time=on[key], duration=round(duration, 6), midi=pitch))
    if not events:
        raise ValueError("No timed, visible noteheads found")
    events.sort(key=lambda e: (e["time"], e["voice"], e["midi"]))
    return events, round(clock[-1]["tstamp"] / 1000, 6)


def _tiles(svg, page, directory):
    """Rasterize each slice independently in the same coordinate system."""
    # The outer viewBox is in Verovio units. The inner one and all glyphs
    # are in tenths of a unit. Flatten before advancing the crop window.
    _, _, width, height = map(int, svg.attrib["viewBox"].split())
    width *= PX_PER_UNIT
    height *= PX_PER_UNIT
    page.tag = f"{SVG}g"
    del page.attrib["viewBox"]
    for parent in svg.iter():
        for node in list(parent):
            if "bounding-box" in node.get("class", "").split():
                parent.remove(node)
    ET.register_namespace("", SVG[1:-1])
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tiles = []
    scale = 10 / PX_PER_UNIT
    for left in range(0, width, TILE_WIDTH):
        w = min(TILE_WIDTH, width - left)
        svg.set("viewBox", f"{left * scale} 0 {w * scale} {height * scale}")
        svg.set("width", str(w))
        svg.set("height", str(height))
        png = resvg_py.svg_to_bytes(
            svg_string=ET.tostring(svg, encoding="unicode"),
            background="#ffffff",
            skip_system_fonts=True,
        )
        file = directory / f"score-{len(tiles) + 1:04d}.png"
        file.write_bytes(png)
        tiles.append(dict(image=file.name, width_px=w, height_px=height, x_px=left, y_px=0))
    return width, height, tiles


def engrave(input_path: Path, output_dir: Path) -> Path:
    """Create scroll.json and adjacent images for a single or grand staff."""
    try:
        data = _read_score(Path(input_path))
    except ET.ParseError as exc:
        raise ValueError(f"Invalid XML: {exc}") from exc
    toolkit = verovio.toolkit()
    toolkit.setInputFrom("musicxml")
    options = {
        "breaks": "none",
        "expandNever": True,
        "adjustPageHeight": True,
        "adjustPageWidth": True,
        "header": "none",
        "footer": "none",
        "unit": UNIT,
        "svgViewBox": True,
        "svgBoundingBoxes": True,
        "svgAdditionalAttribute": ["staff@n"],
        "svgTextAsPaths": True,
        "xmlIdChecksum": True,
    }
    if not toolkit.setOptions(options) or not toolkit.loadData(data):
        raise ValueError("Verovio could not engrave this MusicXML file")
    svg = fromstring(toolkit.renderToSVG(1))
    page = svg.find(f"{SVG}svg[@class='definition-scale']")
    if page is None or toolkit.getPageCount() != 1:
        raise ValueError("Expected a continuous staff on one page")
    heads = _noteheads(page)
    events, end_time = _timing(toolkit, heads)
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    width, height, tiles = _tiles(svg, page, directory)
    if not all(0 <= e["x_px"] < width and 0 <= e["y_px"] < height for e in events):
        raise ValueError("A note lies outside the engraved page")
    scroll = {
        "width_px": width,
        "height_px": height,
        "staff_space_px": UNIT * 2 * PX_PER_UNIT,
        "start_time": 0,
        "end_time": end_time,
        "image_mode": "black-on-white",
        "tiles": tiles,
        "events": events,
    }
    manifest = directory / "scroll.json"
    manifest.write_text(json.dumps(scroll, indent=2) + "\n", encoding="utf-8")
    return manifest
