"""The resident worker the macOS app keeps open (`launchtower.py worker`, read by LaunchTowerBridge.swift).

What must hold: the first line says the worker is ready; every request line gets exactly one answer line; nothing a
command does (print, read the input, start a child process, change the environment, set a signal handler, raise
SystemExit) can corrupt an answer, swallow the next request or leak into the next request; a request cut off before its
newline is never run."""
import inspect
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import launchtower
import workflow

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "launchtower.py"


def lines(payloads):
    return b"".join((item if isinstance(item, bytes) else json.dumps(item, ensure_ascii=False).encode()) + b"\n"
                    for item in payloads)


class InProcessWorkerTests(unittest.TestCase):
    """serve_worker on byte streams: fast, and able to stand in for a command that misbehaves."""

    def serve(self, raw, workspace):
        answers = io.BytesIO()
        code = launchtower.serve_worker(Path(workspace), io.BytesIO(raw), answers)
        return code, [json.loads(line) for line in answers.getvalue().splitlines()]

    def test_hello_first_then_one_answer_per_request(self):
        with tempfile.TemporaryDirectory() as folder:
            code, answers = self.serve(lines([{"args": ["list"]}, {"args": ["list"]}]), folder)
        self.assertEqual(code, 0)
        self.assertEqual(answers[0], launchtower.WORKER_HELLO)
        self.assertEqual(answers[1:], [{"legacy": [], "releases": []}] * 2)

    def test_bad_requests_are_answered_and_the_worker_goes_on(self):
        bad = [b"{not json", b"\xff\xfe", b"[1, 2]", {"args": "list"}, {"args": []}, {"args": ["list", 3]},
               {"args": ["list"], "workspace": 3}, {"args": ["list"], "workspace": "  "},
               {"args": ["no-such-command"]}, {"args": ["list", "--help"]}, {"args": ["worker"]}]
        with tempfile.TemporaryDirectory() as folder:
            code, answers = self.serve(lines([*bad, {"args": ["list"]}]), folder)
        self.assertEqual(code, 0)
        self.assertEqual(len(answers), 1 + len(bad) + 1)
        for answer in answers[1:-1]:
            self.assertIsInstance(answer.get("error"), str)
            self.assertTrue(answer["error"])
        self.assertIn("invalid choice", answers[9]["error"])
        self.assertIn("--help", answers[10]["error"])
        self.assertEqual(answers[-1], {"legacy": [], "releases": []})

    def test_blank_lines_get_no_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            _, answers = self.serve(b"\n   \n" + lines([{"args": ["list"]}]), folder)
        self.assertEqual(len(answers), 2)

    def test_a_request_cut_off_before_its_newline_is_never_run(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(launchtower, "run_parsed") as run:
            _, answers = self.serve(json.dumps({"args": ["list"]}).encode(), folder)
        run.assert_not_called()
        self.assertEqual(answers, [launchtower.WORKER_HELLO])

    def test_workspace_of_a_request_overrides_the_default(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            _, answers = self.serve(lines([{"args": ["list"], "workspace": second}]), first)
            self.assertEqual(answers[1], {"legacy": [], "releases": []})
            self.assertTrue((Path(second) / "delivery.sqlite3").is_file())
            self.assertFalse((Path(first) / "delivery.sqlite3").exists())

    def test_database_removed_between_requests_is_created_again(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "delivery.sqlite3"
            seen = []

            def run(args):
                seen.append(database.exists())
                result = original(args)
                database.unlink()
                return result

            original = launchtower.run_parsed
            with patch.object(launchtower, "run_parsed", side_effect=run):
                _, answers = self.serve(lines([{"args": ["list"]}, {"args": ["list"]}]), folder)
        self.assertEqual(answers[1:], [{"legacy": [], "releases": []}] * 2)
        self.assertEqual(seen, [False, False])

    def test_system_exit_in_a_command_is_answered_and_stops_the_worker(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(launchtower, "run_parsed", side_effect=SystemExit(143)) as run:
            code, answers = self.serve(lines([{"args": ["list"]}, {"args": ["list"]}]), folder)
        self.assertEqual(code, 0)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(answers[1], {"error": launchtower.WORKER_STOPPED})
        self.assertEqual(len(answers), 2)

    def test_keyboard_interrupt_in_a_command_is_answered_and_stops_the_worker(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(launchtower, "run_parsed", side_effect=KeyboardInterrupt) as run:
            _, answers = self.serve(lines([{"args": ["list"]}, {"args": ["list"]}]), folder)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(answers[1:], [{"error": launchtower.WORKER_STOPPED}])

    def test_progress_is_written_before_the_answer_and_only_when_asked(self):
        def command(parsed):
            launchtower.announce("build", {"id": "timer/ios/1.0/3/production"})
            launchtower.announce("store")
            return 0, {"done": True}

        asked, plain = {"args": ["list"], "progress": True}, {"args": ["list"]}
        with tempfile.TemporaryDirectory() as folder, patch.object(launchtower, "run_parsed", side_effect=command):
            answers = io.BytesIO()
            # "progress" has to be true itself, and asking once does not carry to the next request.
            launchtower.serve_worker(Path(folder), io.BytesIO(lines([asked, plain, {**plain, "progress": "yes"}])), answers)
        raw = answers.getvalue().splitlines()
        self.assertEqual([json.loads(line) for line in raw[1:]], [
            ["progress", {"stage": "build", "release": "timer/ios/1.0/3/production"}], ["progress", {"stage": "store"}],
            {"done": True}, {"done": True}, {"done": True}])
        # The Mac app tells the two apart by how the line starts; an answer is always an object.
        self.assertTrue(all(line.startswith(b'["progress",') for line in raw[1:3]))
        self.assertTrue(all(line.startswith(b"{") for line in raw[3:]))
        self.assertIsNone(launchtower.LISTENER)

    def test_progress_nobody_can_read_does_not_fail_the_command(self):
        def gone(stage, release):
            raise BrokenPipeError

        with patch.object(launchtower, "LISTENER", gone):
            launchtower.announce("build")
        with patch.object(launchtower, "LISTENER", None):
            launchtower.announce("build")
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(launchtower, "run_parsed", side_effect=SystemExit(143)):
            self.serve(lines([{"args": ["list"], "progress": True}]), folder)
        self.assertIsNone(launchtower.LISTENER)

    def test_every_announced_part_has_a_working_word_in_the_mac_app(self):
        source = inspect.getsource(launchtower)
        named = set(re.findall(r'announce\("([a-z_]+)"', source))
        # The audits and the runnable tasks are announced by their own names.
        checks = [{"name": name, "state": "pending"} for name in (
            "source", "build_preflight", "metadata", "qa", "artifact", "screenshots", "conditions", *launchtower.MANUAL)]
        with tempfile.TemporaryDirectory() as folder:
            audits = set(workflow.pending_audits({"metadata": folder}, {"checks": checks}, ("pending",)))
        chosen = re.search(r"task = next\(.*?\), None\)", inspect.getsource(launchtower.resume_release), re.S).group(0)
        tasks = {code for group in re.findall(r'item\["code"\] (?:in \{([^}]+)\}|== ("[a-z_]+"))', chosen)
                 for code in re.findall(r'"([a-z_]+)"', "".join(group))}
        self.assertEqual(named, {"store", "device", "build", "build_wait", "approval"})
        self.assertEqual(audits, {"source", "build_preflight", "metadata"})
        self.assertEqual(len(tasks), 8)
        self.assertEqual(named | audits | tasks, set(launchtower.STAGES))
        screen = (Path(launchtower.__file__).resolve().parents[1] / "desktop/Sources/SimpleStatus.swift").read_text(encoding="utf-8")
        table = re.search(r"static func stageTitle\(.*?\]\[name\]", screen, re.S).group(0)
        words = dict(re.findall(r'"([a-z_]+)": "([^"]+)"', table))
        self.assertEqual(set(words), set(launchtower.STAGES))
        # A working word is short and says what is going on, never a command or a count.
        for word in words.values():
            self.assertLessEqual(len(word), 12, word)
            self.assertTrue(word.endswith(("中", "待ち")), word)

    def test_an_answer_that_is_not_json_is_reported_not_half_written(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(launchtower, "run_parsed", return_value=(0, {"path": Path("/x"), "items": {1, 2}})):
            _, answers = self.serve(lines([{"args": ["list"]}]), folder)
        self.assertIn("JSON", answers[1]["error"])

    def test_answers_are_one_line_even_when_text_has_line_breaks(self):
        payload = {"message": "一行目\n二行目\r\n 三行目"}
        with tempfile.TemporaryDirectory() as folder, patch.object(launchtower, "run_parsed", return_value=(0, payload)):
            answers = io.BytesIO()
            launchtower.serve_worker(Path(folder), io.BytesIO(lines([{"args": ["list"]}])), answers)
        raw = answers.getvalue().split(b"\n")
        self.assertEqual(raw[-1], b"")
        self.assertEqual(len(raw), 3)
        self.assertEqual(json.loads(raw[1]), payload)

    def test_environment_folder_and_signals_do_not_carry_to_the_next_request(self):
        before_folder = os.getcwd()
        before_handler = signal.getsignal(signal.SIGHUP)
        observed = []

        def run(args):
            observed.append((os.environ.get("LAUNCHTOWER_WORKER_PROBE"), os.getcwd(), signal.getsignal(signal.SIGHUP)))
            os.environ["LAUNCHTOWER_WORKER_PROBE"] = "changed"
            os.chdir(tempfile.gettempdir())
            signal.signal(signal.SIGHUP, lambda *_: None)
            return 0, {"ok": True}

        try:
            with tempfile.TemporaryDirectory() as folder, patch.object(launchtower, "run_parsed", side_effect=run):
                self.serve(lines([{"args": ["list"]}, {"args": ["list"]}]), folder)
        finally:
            os.environ.pop("LAUNCHTOWER_WORKER_PROBE", None)
            os.chdir(before_folder)
            signal.signal(signal.SIGHUP, before_handler)
        self.assertEqual(observed[1], (None, before_folder, before_handler))
        self.assertNotIn("LAUNCHTOWER_WORKER_PROBE", os.environ)

    def test_a_list_default_of_the_reused_parser_is_not_shared(self):
        seen = []

        def run(args):
            seen.append(list(args.url))
            args.url.append("https://example.com/changed")
            return 0, {"ok": True}

        with tempfile.TemporaryDirectory() as folder, patch.object(launchtower, "run_parsed", side_effect=run):
            self.serve(lines([{"args": ["pages-check"]}, {"args": ["pages-check"]}]), folder)
        self.assertEqual(seen, [[], []])

    def test_the_parser_is_built_once_per_worker(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(launchtower, "build_parser", wraps=launchtower.build_parser) as built:
            self.serve(lines([{"args": ["list"]}] * 3), folder)
        self.assertEqual(built.call_count, 1)

    def test_a_closed_answer_pipe_ends_the_worker_quietly(self):
        class Closed(io.BytesIO):
            def write(self, data):
                raise BrokenPipeError

        with tempfile.TemporaryDirectory() as folder:
            code = launchtower.serve_worker(Path(folder), io.BytesIO(lines([{"args": ["list"]}])), Closed())
        self.assertEqual(code, 0)

    def test_one_shot_answer_that_is_not_json_is_still_one_json_line(self):
        with patch.object(launchtower, "parse") as parse, \
                patch.object(launchtower, "run_parsed", return_value=(0, {"value": object()})), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            parse.return_value.command = "list"
            self.assertEqual(launchtower.main(), 0)
        self.assertIn("JSON", json.loads(out.getvalue())["error"])


class ResidentWorkerProcessTests(unittest.TestCase):
    """The real process, as the macOS app starts it."""

    def spawn(self, workspace, script=SCRIPT, *extra):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.Popen([sys.executable, str(script), "--workspace", str(workspace), "worker", *extra],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

    def read_line(self, process, timeout=30):
        """One answer line, or a failure (not a hang) when none comes."""
        result = []
        reader = threading.Thread(target=lambda: result.append(process.stdout.readline()), daemon=True)
        reader.start()
        reader.join(timeout)
        if reader.is_alive():
            process.kill()
            reader.join(5)
            self.fail(f"the worker gave no answer within {timeout} s")
        self.assertTrue(result[0].endswith(b"\n"), "the worker closed its answers")
        return result[0]

    def ask(self, process, payload):
        process.stdin.write(lines([payload]))
        process.stdin.flush()
        return json.loads(self.read_line(process))

    def finish(self, process):
        process.stdin.close()
        try:
            remaining = process.stdout.read()
            process.wait(timeout=30)
        finally:
            process.stdout.close()
            process.stderr.close()
        return remaining

    def test_requests_answers_and_end_of_input(self):
        with tempfile.TemporaryDirectory() as folder:
            process = self.spawn(folder)
            self.assertEqual(json.loads(self.read_line(process)), launchtower.WORKER_HELLO)
            self.assertEqual(self.ask(process, {"args": ["list"]}), {"legacy": [], "releases": []})
            self.assertIn("error", self.ask(process, b"{not json"))
            self.assertIn("regions", self.ask(process, {"args": ["defaults"]})["defaults"])
            self.assertEqual(self.finish(process), b"")
            self.assertEqual(process.returncode, 0)

    def test_a_command_that_reads_standard_input_does_not_take_the_next_request(self):
        with tempfile.TemporaryDirectory() as folder:
            process = self.spawn(folder)
            self.read_line(process)
            # tester-check reads the addresses from standard input. In the worker that input carries the requests, so
            # it is refused with the reason (a count of zero would look like an answer), and the list request written
            # right behind it is still answered.
            process.stdin.write(lines([{"args": ["tester-check"]}, {"args": ["list"]}]))
            process.stdin.flush()
            checked = json.loads(self.read_line(process))
            listed = json.loads(self.read_line(process))
            self.finish(process)
        self.assertIn("単発の実行", checked["error"])
        self.assertNotIn("testers", checked)
        self.assertEqual(listed, {"legacy": [], "releases": []})

    def test_output_of_a_command_or_its_child_process_never_reaches_the_answers(self):
        # isolate_worker_streams is what the worker runs first. A print, a write to descriptor 1 and a child process
        # that inherits descriptor 1 all go to stderr; a child process cannot read the requests either.
        program = (
            "import os, subprocess, sys\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "import launchtower\n"
            "requests, answers = launchtower.isolate_worker_streams()\n"
            "print('stray print')\n"
            "os.write(1, b'stray write\\n')\n"
            "subprocess.run(['/bin/sh', '-c', 'echo stray child; cat'])\n"
            "answers.write(requests.readline().upper())\n"
            "answers.flush()\n"
        )
        result = subprocess.run([sys.executable, "-c", program], input=b"request\n", capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"REQUEST\n")
        for stray in (b"stray print", b"stray write", b"stray child"):
            self.assertIn(stray, result.stderr)

    def test_terminate_signal_during_a_command_is_answered_then_the_worker_ends(self):
        # android_capture turns a terminate signal into SystemExit so it can put the device back. The worker answers
        # that request and then ends, as a one-shot run would have.
        with tempfile.TemporaryDirectory() as folder:
            helper = Path(folder) / "slow_engine.py"
            helper.write_text(
                "import signal, sys, time\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "import launchtower\n"
                "def slow(args):\n"
                "    signal.signal(signal.SIGTERM, lambda number, frame: (_ for _ in ()).throw(SystemExit(143)))\n"
                "    time.sleep(30)\n"
                "    return 0, {'finished': True}\n"
                "launchtower.run_parsed = slow\n"
                "sys.exit(launchtower.main())\n")
            process = self.spawn(folder, helper)
            self.read_line(process)
            process.stdin.write(lines([{"args": ["list"]}]))
            process.stdin.flush()
            time.sleep(1.5)
            process.send_signal(signal.SIGTERM)
            answer = json.loads(self.read_line(process))
            remaining = self.finish(process)
        self.assertEqual(answer, {"error": launchtower.WORKER_STOPPED})
        self.assertEqual(remaining, b"")
        self.assertEqual(process.returncode, 0)

    def test_after_a_stop_answer_a_later_request_cannot_be_written(self):
        # The caller must be able to tell "not delivered" (safe to send elsewhere) from "delivered, never answered".
        with tempfile.TemporaryDirectory() as folder:
            helper = Path(folder) / "stopping_engine.py"
            helper.write_text(
                "import sys, time\n"
                "from pathlib import Path\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                "import launchtower\n"
                "def stop(args):\n"
                "    raise SystemExit(143)\n"
                "launchtower.run_parsed = stop\n"
                "requests, answers = launchtower.isolate_worker_streams()\n"
                f"launchtower.serve_worker(Path({folder!r}), requests, answers)\n"
                "time.sleep(3)\n")  # still running, and still holding the stream, when the next request is written
            process = self.spawn(folder, helper)
            self.read_line(process)
            self.assertEqual(self.ask(process, {"args": ["list"]}), {"error": launchtower.WORKER_STOPPED})
            self.assertIsNone(process.poll())
            with self.assertRaises(BrokenPipeError):
                process.stdin.write(lines([{"args": ["list"]}]))
                process.stdin.flush()
            process.stdin = None
            process.kill()
            process.wait(timeout=30)
            process.stdout.close()
            process.stderr.close()


class Phase3CacheAndWALTests(unittest.TestCase):
    def test_database_enables_wal_and_reuses_ddl_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            ws = Path(folder)
            with launchtower.database(ws) as db:
                mode = db.execute("PRAGMA journal_mode").fetchone()[0]
                fk = db.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            self.assertEqual(fk, 1)
            with launchtower.database(ws) as db:
                fk2 = db.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(fk2, 1)

    def test_every_connection_sets_synchronous_normal(self):
        with tempfile.TemporaryDirectory() as folder:
            ws = Path(folder)
            for _ in range(3):
                with launchtower.database(ws) as db:
                    self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 1)

    def test_tables_dropped_or_a_ledger_replaced_in_place_are_created_again(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            ws = Path(folder)
            with launchtower.database(ws) as db:
                db.execute("SELECT 1 FROM store_states").fetchall()
            other = sqlite3.connect(ws / "delivery.sqlite3")
            other.execute("DROP TABLE store_states")
            other.commit()
            other.close()
            with launchtower.database(ws) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM store_states").fetchone()[0], 0)
            (ws / "delivery.sqlite3").unlink()
            for leftover in ws.glob("delivery.sqlite3-*"):
                leftover.unlink()
            with launchtower.database(ws) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM releases").fetchone()[0], 0)

    def test_a_read_only_reader_still_opens_the_wal_ledger(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            ws = Path(folder)
            with launchtower.database(ws) as db:
                db.execute("INSERT INTO profiles VALUES ('a', '{}')")
                db.commit()
            reader = sqlite3.connect(f"file:{ws / 'delivery.sqlite3'}?mode=ro", uri=True, timeout=5)
            self.assertEqual(reader.execute("SELECT id FROM profiles").fetchall(), [("a",)])
            reader.close()

    def test_digest_cache_hits_and_invalidates_on_change(self):
        import builds
        with tempfile.TemporaryDirectory() as folder:
            sample = Path(folder) / "sample.bin"
            sample.write_bytes(b"first-content")
            first = builds.digest(sample)
            second = builds.digest(sample)
            self.assertEqual(first, second)
            sample.write_bytes(b"second-different-content")
            third = builds.digest(sample)
            self.assertNotEqual(first, third)
            with self.assertRaises(ValueError):
                builds.verified_digest(sample, first)
            self.assertEqual(builds.verified_digest(sample, third), third)


if __name__ == "__main__":
    unittest.main()
