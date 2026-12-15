import argparse
import json
import struct
from datetime import date
from pathlib import Path
import tempfile
import unittest

import app_preview
from app_preview import check, check_file, specs
from launchtower import database, execute
from video_probe import ProbeError, probe

IDENTITY = (0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
TURNED = (0, 0x10000, 0, -0x10000, 0, 0, 0, 0, 0x40000000)
SKEWED = (0x10000, 0x8000, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


def box(kind, body):
    return struct.pack(">I4s", 8 + len(body), kind) + body


def track(width, height, codec=b"avc1", handler=b"vide", matrix=IDENTITY, wide=False, enabled=True, entry=None):
    """A track holding one sample description and no samples: a header, nothing to play."""
    flags = b"\0\0\1" if enabled else b"\0\0\0"
    if wide:
        header = b"\1" + flags + bytes(32) + bytes(8) + bytes(8) + struct.pack(">9i", *matrix) + struct.pack(">II", width << 16, height << 16)
    else:
        header = b"\0" + flags + bytes(20) + bytes(8) + bytes(8) + struct.pack(">9i", *matrix) + struct.pack(">II", width << 16, height << 16)
    if entry is None:
        entry = box(codec, bytes(6) + struct.pack(">H", 1) + bytes(16) + struct.pack(">HH", width, height) + bytes(50))
    table = box(b"stbl", box(b"stsd", bytes(4) + struct.pack(">I", 1) + entry))
    media = box(b"mdia", box(b"hdlr", bytes(8) + handler + bytes(13)) + box(b"minf", table))
    return box(b"trak", box(b"tkhd", header) + media)


def sound(codec=b"mp4a", channels=2, rate=48000, version=0, enabled=True):
    """A sound track: an ISO / QuickTime version 0 description, or a QuickTime version 2 one with a float rate."""
    if version == 2:
        body = (bytes(6) + struct.pack(">H", 1) + struct.pack(">HH", 2, 0) + bytes(4)
                + struct.pack(">HHhHI", 3, 16, -2, 0, 65536) + struct.pack(">I", 72) + struct.pack(">d", rate)
                + struct.pack(">I", channels) + bytes(20))
    else:
        body = bytes(6) + struct.pack(">H", 1) + bytes(8) + struct.pack(">HH", channels, 16) + bytes(4) + struct.pack(">I", rate << 16)
    return track(0, 0, handler=b"soun", enabled=enabled, entry=box(codec, body))


def movie(seconds=20, width=886, height=1920, timescale=600, tracks=None, wide=False, extra=b"", audio=None, **options):
    """The bytes of a tiny MP4: a file type box, a movie header and no media data. Without `tracks` it holds a video
    track and the sound tracks in `audio` (one stereo AAC track when not given)."""
    ticks = round(seconds * timescale)
    if wide:
        header = box(b"mvhd", b"\1\0\0\0" + bytes(16) + struct.pack(">IQ", timescale, ticks) + bytes(80))
    else:
        header = box(b"mvhd", bytes(4) + bytes(8) + struct.pack(">II", timescale, ticks) + bytes(80))
    audio = [sound()] if audio is None else audio
    body = header + b"".join(tracks if tracks is not None else [track(width, height, wide=wide, **options), *audio]) + extra
    return box(b"ftyp", b"isom" + bytes(4) + b"isomavc1") + box(b"moov", body) + box(b"mdat", b"")


class Files(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write(self, name="preview.mp4", data=None, **options):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(movie(**options) if data is None else data)
        return path

    def result(self, name="preview.mp4", kind=None, data=None, **options):
        return check_file(self.write(name, data, **options), kind)

    def states(self, *args, **options):
        result = self.result(*args, **options)
        return result["state"], {item["name"]: item["state"] for item in result["checks"]}


class ProbeTests(Files):
    def test_length_size_and_codec_are_read_from_the_header(self):
        video = probe(self.write(seconds=22.5, width=1920, height=886))
        self.assertEqual((22.5, 1920, 886, "avc1", 0), (video["seconds"], video["width"], video["height"],
                                                        video["codec"], video["rotation"]))

    def test_a_64_bit_header_and_a_64_bit_box_size_are_read(self):
        self.assertEqual(18, probe(self.write(seconds=18, wide=True))["seconds"])
        data = movie()
        start = data.index(b"moov") - 4
        end = start + struct.unpack_from(">I", data, start)[0]
        large = struct.pack(">I4sQ", 1, b"moov", end - start + 8) + data[start + 8:end]
        self.assertEqual(20, probe(self.write(data=data[:start] + large + data[end:]))["seconds"])

    def test_a_quarter_turn_swaps_the_size_and_any_other_matrix_is_not_guessed(self):
        video = probe(self.write(width=1920, height=886, matrix=TURNED))
        self.assertEqual((886, 1920, 1920, 886, 90), (video["width"], video["height"], video["coded_width"],
                                                     video["coded_height"], video["rotation"]))
        with self.assertRaises(ProbeError):
            probe(self.write(matrix=SKEWED))

    def test_a_file_that_is_not_a_playable_movie_header_is_an_error_not_a_value(self):
        good = movie()
        cases = {"empty": b"", "text": b"this is not a video\n" * 20, "cut in a box header": good[:5],
                 "cut in the movie header": good[:good.index(b"moov") + 40], "no movie header": box(b"ftyp", b"isom" + bytes(4)),
                 "no video track": movie(tracks=[track(0, 0, codec=b"mp4a", handler=b"soun")]),
                 "two video tracks": movie(tracks=[track(886, 1920), track(886, 1920)]),
                 "no length": movie(seconds=0), "fragmented": movie(extra=box(b"mvex", b"")),
                 "zero size": movie(width=0, height=0), "box larger than the file": struct.pack(">I4s", 9999, b"ftyp") + bytes(16),
                 "box smaller than its header": struct.pack(">I4s", 4, b"ftyp") + bytes(16),
                 "png": b"\x89PNG\r\n\x1a\n" + bytes(64)}
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(ProbeError):
                probe(self.write(data=data))
        with self.assertRaises(ProbeError):
            probe(self.root / "missing.mp4")

    def test_the_media_data_is_never_read(self):
        # A sparse 2 GB media box in front of the header: reading it would take the memory, seeking past it does not.
        path = self.root / "large.mp4"
        tail = movie()
        tail = tail[tail.index(b"moov") - 4:]
        with path.open("wb") as stream:
            stream.write(box(b"ftyp", b"isom" + bytes(4)))
            length = 2 * 1024**3
            stream.write(struct.pack(">I4sQ", 1, b"mdat", length))
            stream.seek(length - 16, 1)
            stream.write(tail)
        self.assertEqual(20, probe(path)["seconds"])


class DataTests(unittest.TestCase):
    def raw(self):
        return json.loads(app_preview.DATA.read_text(encoding="utf-8"))

    def test_every_fact_names_apples_page_and_the_day_it_was_read(self):
        raw = self.raw()
        for entry in [raw["limits"], *raw["codecs"], *raw["resolutions"], *raw["audio"]]:
            self.assertTrue(entry["source_url"].startswith("https://developer.apple.com/"), entry["id"])
            self.assertEqual("verified", entry["status"], entry["id"])
            self.assertTrue(entry["verified_on"] and entry["source_note"], entry["id"])

    def test_the_real_data_loads_whole(self):
        spec = specs()
        raw = self.raw()
        self.assertEqual((500_000_000, 15, 30, 3), (spec["max_bytes"], spec["min_seconds"], spec["max_seconds"], spec["max_count"]))
        self.assertEqual({"avc1", "apch"}, set(spec["codecs"]))
        self.assertEqual({"avc1", "apch"}, set(spec["audio"]))
        self.assertEqual(len(raw["resolutions"]), len(spec["resolutions"]))
        self.assertFalse(spec["stale"])


class CheckTests(Files):
    def test_a_file_within_every_limit_is_accepted(self):
        state, checks = self.states()
        self.assertEqual("accepted", state)
        self.assertEqual({"extension", "size", "duration", "resolution", "codec", "audio_codec", "audio_rate", "audio_layout"},
                         set(checks))
        self.assertEqual({"accepted"}, set(checks.values()))

    def test_15_and_30_seconds_are_inside_and_a_frame_beyond_is_outside(self):
        for seconds, expected in ((15, "accepted"), (30, "accepted"), (14.99, "rejected"), (30.01, "rejected"),
                                  (5, "rejected"), (90, "rejected")):
            with self.subTest(seconds):
                state, checks = self.states(seconds=seconds, timescale=6000)
                self.assertEqual((expected, expected), (state, checks["duration"]))
        self.assertIn("15〜30 秒の範囲外", self.result(seconds=31)["checks"][2]["message"])

    def test_every_accepted_resolution_passes_and_one_pixel_off_fails(self):
        spec = specs()
        listed = {(item["kind"], size) for item in spec["resolutions"] for size in item["sizes"]}
        for kind, (width, height) in sorted(listed):
            with self.subTest(kind=kind, size=(width, height)):
                self.assertEqual("accepted", self.states(kind=kind, width=width, height=height)[1]["resolution"])
                for near in ((width + 1, height), (width, height - 1)):
                    if (kind, near) not in listed:
                        self.assertEqual("rejected", self.states(kind=kind, width=near[0], height=near[1])[1]["resolution"])

    def test_a_device_resolution_is_not_an_accepted_resolution(self):
        for size in ((1290, 2796), (2064, 2752), (2880, 1800)):
            result = self.result(width=size[0], height=size[1])
            self.assertEqual("rejected", result["state"])
            self.assertIn("Accepted resolutions", result["checks"][3]["message"])

    def test_mac_tv_and_vision_take_landscape_only(self):
        for kind, (width, height) in (("mac", (1920, 1080)), ("tv", (1920, 1080)), ("vision", (3840, 2160))):
            self.assertEqual("accepted", self.states(kind=kind, width=width, height=height)[1]["resolution"])
            self.assertEqual("rejected", self.states(kind=kind, width=height, height=width)[1]["resolution"])

    def test_a_resolution_of_another_kind_is_refused_and_says_whose_it_is(self):
        result = self.result(kind="mac", width=886, height=1920)
        self.assertEqual("rejected", result["state"])
        self.assertIn("iPhone", result["checks"][3]["message"])
        self.assertEqual("accepted", self.states(kind="iphone", width=886, height=1920)[0])

    def test_a_turned_video_is_judged_as_shown_and_says_the_turn_is_unconfirmed(self):
        result = self.result(width=1920, height=886, matrix=TURNED, kind="iphone")
        row = result["checks"][3]
        self.assertEqual(("accepted", 886, 1920, 90), (row["state"], row["width"], row["height"], row["rotation"]))
        self.assertIn("未確認", row["message"])

    def test_only_h264_and_prores_422_hq_are_accepted_and_prores_only_in_mov(self):
        self.assertEqual("accepted", self.states("a.m4v")[1]["codec"])
        self.assertEqual("accepted", self.states("a.mov", codec=b"apch")[1]["codec"])
        result = self.result("a.mp4", codec=b"apch")
        self.assertEqual(("rejected", "rejected"), (result["state"], result["checks"][4]["state"]))
        self.assertIn(".mov", result["checks"][4]["message"])
        for codec in (b"hvc1", b"apcn", b"apcs", b"ap4h", b"av01", b"mp4v"):
            with self.subTest(codec):
                self.assertEqual("rejected", self.states("a.mov", codec=codec)[1]["codec"])

    def test_the_extension_is_checked_whatever_the_case(self):
        self.assertEqual("accepted", self.states("A.MOV")[1]["extension"])
        for name in ("a.avi", "a.webm", "a"):
            state, checks = self.states(name)
            self.assertEqual(("rejected", "rejected"), (state, checks["extension"]))

    def test_more_than_500_megabytes_is_refused_without_writing_such_a_file(self):
        path = self.write()
        rows = lambda size: {item["name"]: item["state"] for item in check_file(path, size=size)["checks"]}
        self.assertEqual("accepted", rows(500_000_000)["size"])
        self.assertEqual("rejected", rows(500_000_001)["size"])

    def test_a_file_with_only_a_video_extension_is_unreadable_never_accepted(self):
        cases = {"empty.mp4": b"", "text.mov": b"not a video\n" * 10, "cut.m4v": movie()[:60],
                 "sound.mp4": movie(tracks=[track(0, 0, codec=b"mp4a", handler=b"soun")])}
        for name, data in cases.items():
            with self.subTest(name):
                result = self.result(name, data=data)
                self.assertEqual("unreadable", result["state"])
                self.assertEqual(("container", "unreadable"), (result["checks"][-1]["name"], result["checks"][-1]["state"]))
                self.assertIn("未確認", result["checks"][-1]["message"])
                self.assertNotIn("duration", [item["name"] for item in result["checks"]])

    def test_the_result_names_the_file_not_its_folder(self):
        result = self.result("deep/folder/shot.mp4")
        self.assertEqual("shot.mp4", result["file"])
        self.assertNotIn(str(self.root), json.dumps(result, ensure_ascii=False))


class AudioTests(Files):
    def test_the_sound_tracks_are_read_from_the_header(self):
        video = probe(self.write(audio=[sound(b"lpcm", 2, 44100, version=2), sound(channels=1, enabled=False)]))
        self.assertEqual([{"codec": "lpcm", "channels": 2, "sample_rate": 44100, "enabled": True},
                          {"codec": "mp4a", "channels": 1, "sample_rate": 48000, "enabled": False}], video["audio"])
        self.assertEqual(1, video["disabled_tracks"])

    def test_stereo_aac_at_44_1_and_48_khz_is_accepted_as_one_or_two_tracks(self):
        for audio in ([sound(rate=44100)], [sound()], [sound(channels=1), sound(channels=1)]):
            self.assertEqual("accepted", self.states(audio=audio)[0], audio)

    def test_another_rate_or_layout_is_refused(self):
        self.assertEqual("rejected", self.states(audio=[sound(rate=32000)])[1]["audio_rate"])
        for audio in ([sound(channels=1)], [sound(channels=6)], [sound(), sound()]):
            self.assertEqual("rejected", self.states(audio=audio)[1]["audio_layout"], audio)

    def test_h264_takes_only_aac_and_prores_leaves_other_pcm_codes_unverified(self):
        self.assertEqual("rejected", self.states(audio=[sound(b"lpcm", version=2)])[1]["audio_codec"])
        prores = {"name": "preview.mov", "codec": b"apch"}
        self.assertEqual("accepted", self.states(audio=[sound(b"lpcm", version=2)], **prores)[1]["audio_codec"])
        self.assertEqual(("unverified", "unverified"),
                         (lambda state, checks: (state, checks["audio_codec"]))(*self.states(audio=[sound(b"sowt")], **prores)))

    def test_no_audio_and_a_disabled_track_warn_without_changing_the_state(self):
        state, checks = self.states(audio=[])
        self.assertEqual(("accepted", "warning"), (state, checks["audio"]))
        state, checks = self.states(audio=[sound(enabled=False)])
        self.assertEqual(("accepted", "warning"), (state, checks["tracks"]))

    def test_a_rate_that_cannot_be_read_is_unverified_not_guessed(self):
        state, checks = self.states(audio=[sound(rate=0)])
        self.assertEqual(("unverified", "unverified"), (state, checks["audio_rate"]))

    def test_without_the_audio_entries_the_audio_is_unverified(self):
        spec = specs()
        spec["audio"] = {}
        result = check_file(self.write(), spec=spec)
        self.assertEqual("unverified", result["state"])
        self.assertIn("audio", {item["name"] for item in result["checks"]})


class ReportTests(Files):
    def test_a_folder_is_checked_file_by_file_and_the_worst_state_wins(self):
        self.write("ja/one.mp4")
        self.write("ja/two.mov", seconds=40)
        self.write("ja/broken.m4v", data=b"")
        self.write("ja/notes.txt", data=b"not a video")
        report = check(self.root)
        self.assertEqual("rejected", report["state"])
        self.assertEqual({"one.mp4": "accepted", "two.mov": "rejected", "broken.m4v": "unreadable"},
                         {item["file"]: item["state"] for item in report["files"]})
        self.assertTrue(any("3 本まで" in note for note in report["notes"]))
        self.assertTrue(any("端末の枠" in note for note in report["notes"]))
        self.assertTrue(report["source_url"].startswith("https://") and report["verified_on"])

    def test_apple_double_files_and_hidden_folders_are_not_taken_for_videos(self):
        # macOS writes `._<name>` beside a file copied to a non-Mac disk: its resource fork, which no reader takes for a video.
        self.write("ja/one.mp4")
        self.write("ja/._one.mp4", data=b"\0\5\x16\7 resource fork")
        self.write(".hidden/two.mov", data=b"")
        report = check(self.root)
        self.assertEqual("accepted", report["state"])
        self.assertEqual(["one.mp4"], [item["file"] for item in report["files"]])
        only = self.root / "only"
        only.mkdir()
        (only / "._clip.mov").write_bytes(b"\0\5\x16\7")
        with self.assertRaisesRegex(ValueError, "動画ファイル"):
            check(only)

    def test_unreadable_outranks_accepted_and_all_accepted_is_accepted(self):
        self.write("one.mp4")
        self.assertEqual("accepted", check(self.root)["state"])
        self.write("broken.mp4", data=b"")
        self.assertEqual("unreadable", check(self.root)["state"])

    def test_a_missing_path_or_a_folder_without_videos_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "動画ファイルかフォルダ"):
            check(self.root / "missing.mp4")
        with self.assertRaisesRegex(ValueError, "動画ファイル"):
            check(self.root)

    def test_the_command_returns_the_report_and_saves_nothing(self):
        path = self.write("preview.mp4")
        folder = self.root / "workspace"
        folder.mkdir()
        with database(folder) as db:
            before = {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                      for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
            result = execute(folder, db, argparse.Namespace(command="preview-check", path=str(path), kind="iphone"))
            after = {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in before}
        self.assertEqual("accepted", result["preview_check"]["state"])
        self.assertEqual(before, after)


class SpecStateTests(Files):
    def spec(self, change=None, today=date(2026, 12, 9)):
        raw = json.loads(app_preview.DATA.read_text(encoding="utf-8"))
        if change:
            change(raw)
        path = self.root / "specs.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        return specs(today, path)

    def test_unreadable_limits_make_every_file_unverified(self):
        path = self.write()
        broken = self.root / "broken.json"
        broken.write_text("{", encoding="utf-8")
        changes = (lambda raw: raw["limits"].update(status="unverified"), lambda raw: raw.pop("limits"),
                   lambda raw: raw["limits"].update(verified_on="2027-01-01"),
                   lambda raw: raw["limits"].update(max_megabytes="500"), lambda raw: raw["limits"].update(min_seconds=40))
        for spec in [specs(path=broken), specs(path=self.root / "missing.json"), *map(self.spec, changes)]:
            self.assertIsNone(spec)
            result = check_file(path, spec={})
            self.assertEqual(("unverified", "specs"), (result["state"], result["checks"][0]["name"]))
        self.assertEqual("unverified", check(path, spec={})["state"])

    def test_an_unverified_codec_or_resolution_is_not_used(self):
        path = self.write()

        def drop_codecs(raw):
            for entry in raw["codecs"]:
                entry["status"] = "unverified"

        def drop_sizes(raw):
            for entry in raw["resolutions"]:
                entry["status"] = "unverified"

        rows = {item["name"]: item["state"] for item in check_file(path, spec=self.spec(drop_codecs))["checks"]}
        self.assertEqual(("unverified", "accepted"), (rows["codec"], rows["resolution"]))
        result = check_file(path, spec=self.spec(drop_sizes))
        rows = {item["name"]: item["state"] for item in result["checks"]}
        self.assertEqual(("unverified", "unverified", "accepted"), (result["state"], rows["resolution"], rows["codec"]))

    def test_a_read_older_than_180_days_is_used_and_marked_stale(self):
        path = self.write()
        self.assertFalse(self.spec(today=date(2027, 6, 7))["stale"])
        spec = self.spec(today=date(2027, 6, 8))
        self.assertTrue(spec["stale"])
        report = check(path, spec=spec)
        self.assertEqual("accepted", report["state"])
        self.assertTrue(any("再確認" in note for note in report["notes"]))


if __name__ == "__main__":
    unittest.main()
