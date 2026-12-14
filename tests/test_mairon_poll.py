import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import mairon_chat
import mairon_poll
from mairon_chat import Imessage, Store, create_handler
from mairon_poll import PollSchedule

def poll_tick(*args):
    return mairon_chat.poll_tick(*args)


PEER = "+15551234567"
TOKEN = "test-token-that-is-at-least-thirty-two-characters"
IDS = [
    "f0a1640d-9c12-41ba-884c-2b3d591b0241",
    "f0a1640d-9c12-41ba-884c-2b3d591b0242",
    "f0a1640d-9c12-41ba-884c-2b3d591b0243",
]


class FakeEvent:
    """Injected event: wait(timeout) records the timeout and never really sleeps."""

    def __init__(self, on_wait=None):
        self.flag = False
        self.timeouts = []
        self.on_wait = on_wait

    def wait(self, timeout=None):
        self.timeouts.append(timeout)
        if self.on_wait:
            self.on_wait()
        return self.flag

    def set(self):
        self.flag = True

    def clear(self):
        self.flag = False

    def is_set(self):
        return self.flag


class FakeSchedule:
    def __init__(self, waits=()):
        self.waits, self.kicks, self.stops = list(waits), 0, 0

    def wait(self):
        return self.waits.pop(0) if self.waits else False

    def kick(self):
        self.kicks += 1

    def stop(self):
        self.stops += 1


class ScheduleTests(unittest.TestCase):
    def ticks(self, schedule, count):
        return [schedule.wait() for _ in range(count)]

    def test_t1_ladder_delays(self):
        schedule = PollSchedule()
        delays = []
        for _ in range(8):
            delays.append(schedule.next_delay())
            schedule.step += 1
        self.assertEqual(delays, [5, 10, 20, 40, 80, 160, 300, 300])

    def test_t1_cumulative_check_times(self):
        event = FakeEvent()
        schedule = PollSchedule(event=event)
        self.assertEqual(self.ticks(schedule, 7), [True] * 7)
        self.assertEqual(event.timeouts, [5, 10, 20, 40, 80, 160, 300])
        self.assertEqual(
            [sum(event.timeouts[: i + 1]) for i in range(6)], [5, 15, 35, 75, 155, 315]
        )

    def test_t1_kick_resets_to_five(self):
        schedule = PollSchedule(event=FakeEvent())
        self.ticks(schedule, 3)
        schedule.kick()
        self.assertEqual(schedule.next_delay(), 5)

    def test_t1_kick_causes_no_tick(self):
        event = FakeEvent()
        schedule = PollSchedule(event=event)
        self.ticks(schedule, 3)
        # A kick lands while wait() is blocked: the wait returns "woken", not "due".
        event.on_wait = lambda: (schedule.kick(), setattr(event, "on_wait", None))
        self.assertTrue(schedule.wait())
        self.assertEqual(event.timeouts[-2:], [40, 5])

    def test_t1_kick_at_timeout_boundary_is_not_lost(self):
        event = FakeEvent()
        schedule = PollSchedule(event=event)
        self.ticks(schedule, 4)
        # Timer expires (wait reports False) but a kick takes the lock first.
        event.on_wait = lambda: (schedule.kick(), setattr(event, "on_wait", None))
        event.flag = False
        original = event.wait

        def timed_out(timeout=None):
            original(timeout)
            return False

        event.wait = timed_out
        self.assertTrue(schedule.wait())
        self.assertEqual(event.timeouts[-1], 5)
        self.assertEqual(schedule.step, 1)

    def test_t1_kick_vs_timeout_threads(self):
        schedule = PollSchedule(ladder=(0.001, 0.002), steady=0.003)
        stop = threading.Event()
        seen = []

        def runner():
            while schedule.wait():
                seen.append(schedule.step)
                if stop.is_set():
                    break

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        for _ in range(200):
            schedule.kick()
            self.assertLessEqual(schedule.step, len((0.001, 0.002)) + 1)
        stop.set()
        schedule.stop()
        thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_t1_stop_before_wait_returns_false_without_blocking(self):
        schedule = PollSchedule()
        schedule.stop()
        result = []
        thread = threading.Thread(target=lambda: result.append(schedule.wait()), daemon=True)
        thread.start()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [False])

    def test_t1_stop_during_tick_is_not_lost(self):
        schedule = PollSchedule()
        schedule.kick()  # a tick is "running" after this wake was consumed
        schedule.stop()  # stop lands while the tick runs, before the next wait()
        result = []
        thread = threading.Thread(target=lambda: result.append(schedule.wait()), daemon=True)
        thread.start()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [False])

    def test_t1_stop_unblocks_waiting_thread(self):
        schedule = PollSchedule()
        result = []
        thread = threading.Thread(target=lambda: result.append(schedule.wait()), daemon=True)
        thread.start()
        thread.join(0.1)
        self.assertTrue(thread.is_alive())
        schedule.stop()
        thread.join(1)
        self.assertEqual(result, [False])

    def test_t1_bad_ladder_rejected(self):
        for kwargs in ({"ladder": (0,)}, {"ladder": (-1,)}, {"ladder": ()}, {"steady": 0}):
            with self.assertRaises(ValueError):
                PollSchedule(**kwargs)

    def test_t1_no_busy_loop(self):
        event = FakeEvent()
        schedule = PollSchedule(event=event)
        for _ in range(1000):
            schedule.wait()
        self.assertGreaterEqual(min(event.timeouts), 5)


class FakeRunner:
    """imsg fake. history rows come from replies: {id: (arrival_time, text)}."""

    def __init__(self, clock=None):
        self.clock = clock or (lambda: 0)
        self.replies = {}
        self.history_calls = 0
        self.first_seen = {}
        self.fail_history = False
        self.fail_send = False
        self.sent = []

    def __call__(self, command, **_kwargs):
        if command[1] == "chats":
            row = {"id": 7, "identifier": PEER, "service": "iMessage"}
            return CompletedProcess(command, 0, json.dumps(row), "")
        if command[1] == "send":
            if self.fail_send:
                raise OSError("send failed")
            self.sent.append(command[-1])
            return CompletedProcess(command, 0, "{}", "")
        if command[1] == "history":
            self.history_calls += 1
            if self.fail_history:
                raise OSError("history failed")
            rows = []
            for identifier, (arrival, text) in self.replies.items():
                if self.clock() >= arrival:
                    self.first_seen.setdefault(identifier, self.clock())
                    rows.append(
                        {
                            "sender": PEER,
                            "is_from_me": False,
                            "text": f"MAIRON {identifier} | {text}",
                        }
                    )
            return CompletedProcess(command, 0, "\n".join(map(json.dumps, rows)), "")
        raise AssertionError(command)


def seed(store, identifiers, state="pending"):
    for identifier in identifiers:
        key = "instinct:" + identifier
        store.commit(
            key,
            {
                key: {
                    "id": identifier,
                    "lane": "instinct",
                    "text": "Synthetic",
                    "reply": None,
                    "state": state,
                    "media": [],
                    "lane_config": {"kind": "imessage", "endpoint": None},
                }
            },
        )


class TickTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.store = Store(self.state)
        self.runner = FakeRunner()
        self.imsg = Imessage(PEER, run=self.runner)

    def test_t2_tick_one_history_call_fake_runner(self):
        seed(self.store, IDS[:1])
        self.assertEqual(poll_tick(self.store, self.imsg), 0)
        self.assertEqual(self.runner.history_calls, 1)

    def test_t2_tick_history_reply_is_matched(self):
        seed(self.store, IDS[:1])
        self.runner.replies[IDS[0]] = (0, "answer")
        self.assertEqual(poll_tick(self.store, self.imsg), 1)
        item = self.store.snapshot()["instinct:" + IDS[0]]
        self.assertEqual((item["state"], item["reply"]), ("replied", "answer"))

    def test_t2_tick_no_pending_no_history(self):
        self.assertEqual(poll_tick(self.store, self.imsg), 0)
        self.assertEqual(self.runner.history_calls, 0)

    def messages_db(self, home, texts):
        db_path = home / "Library/Messages/chat.db"
        db_path.parent.mkdir(parents=True)
        with sqlite3.connect(db_path) as db:
            db.executescript(
                """CREATE TABLE chat(chat_identifier TEXT, service_name TEXT, style INT);
                   CREATE TABLE handle(id TEXT);
                   CREATE TABLE message(text TEXT, is_from_me INT, service TEXT,
                       cache_has_attachments INT, date INT, handle_id INT,
                       attributedBody BLOB);
                   CREATE TABLE chat_message_join(chat_id INT, message_id INT);"""
            )
            db.execute("INSERT INTO chat VALUES (?, 'iMessage', 45)", (PEER,))
            db.execute("INSERT INTO handle VALUES (?)", (PEER,))
            for number, text in enumerate(texts, 1):
                db.execute(
                    "INSERT INTO message VALUES (?, 0, 'iMessage', 0, ?, 1, NULL)", (text, number)
                )
                db.execute("INSERT INTO chat_message_join VALUES (1, ?)", (number,))

    def real_imsg(self, home, history_rows=()):
        spawns = []

        def shim(command, **kwargs):
            spawns.append(command)
            rows = [
                {"sender": PEER, "is_from_me": False, "text": text} for text in history_rows
            ]
            return CompletedProcess(command, 0, "\n".join(map(json.dumps, rows)), "")

        patcher = mock.patch.object(mairon_chat.subprocess, "run", shim)
        patcher.start()
        self.addCleanup(patcher.stop)
        home_patch = mock.patch.object(Path, "home", return_value=home)
        home_patch.start()
        self.addCleanup(home_patch.stop)
        imsg = Imessage(PEER, run=shim)
        self.assertIs(imsg.run, mairon_chat.subprocess.run)
        return imsg, spawns

    def test_t2_real_runner_indexed_hit_needs_no_history(self):
        home = self.state / "home"
        self.messages_db(home, [f"MAIRON {IDS[0]} | indexed answer"])
        imsg, spawns = self.real_imsg(home)
        seed(self.store, IDS[:1])
        self.assertEqual(poll_tick(self.store, imsg), 1)
        self.assertEqual([c for c in spawns if "history" in c], [])

    def test_t2_real_runner_history_only_reply_found_every_tick(self):
        # The reply is absent from chat.db text (attributedBody-only); history has it.
        home = self.state / "home"
        self.messages_db(home, [])
        imsg, spawns = self.real_imsg(home, [f"MAIRON {IDS[1]} | body answer"])
        seed(self.store, IDS[:2])
        for _ in range(3):  # three ticks inside the old 15 s throttle
            poll_tick(self.store, imsg)
        histories = [c for c in spawns if "history" in c]
        self.assertEqual(len(histories), 3)
        self.assertEqual(imsg.last_full_read, 0.0)
        self.assertEqual(
            self.store.snapshot()["instinct:" + IDS[1]]["reply"], "body answer"
        )

    def test_t2_replies_full_flag_skips_indexed_and_throttle(self):
        home = self.state / "home"
        self.messages_db(home, [f"MAIRON {IDS[0]} | indexed answer"])
        imsg, spawns = self.real_imsg(home)
        with mock.patch.object(imsg, "indexed_replies") as indexed:
            imsg.replies({IDS[0]}, full=True)
        indexed.assert_not_called()
        self.assertEqual(imsg.last_full_read, 0.0)
        self.assertEqual(len([c for c in spawns if "history" in c]), 1)

    def test_t2_history_failure_keeps_indexed_match(self):
        home = self.state / "home"
        self.messages_db(home, [f"MAIRON {IDS[0]} | indexed answer"])
        imsg, spawns = self.real_imsg(home)
        imsg.run = mairon_chat.subprocess.run = mock.Mock(side_effect=OSError("down"))
        seed(self.store, IDS[:2])
        self.assertEqual(poll_tick(self.store, imsg), 1)
        self.assertEqual(
            self.store.snapshot()["instinct:" + IDS[0]]["state"], "replied"
        )

    def test_t2_tick_log_line(self):
        seed(self.store, IDS[:1])
        with mock.patch.object(sys, "stderr") as err:
            handler = create_handler(
                self.state, TOKEN, PEER, self.runner, schedule=FakeSchedule([True, False])
            )
            handler.watch_replies()
        text = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertEqual(text.count("mairon_poll: tick"), 1)
        self.assertNotIn("Synthetic", text)


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.runner = FakeRunner()

    def handler(self, schedule):
        return create_handler(self.state, TOKEN, PEER, self.runner, schedule=schedule)

    def run_watcher(self, handler):
        thread = threading.Thread(target=handler.watch_replies, daemon=True)
        thread.start()
        return thread

    def test_t2_watch_loop_ticks_until_stopped(self):
        seed(Store(self.state), IDS[:1])
        thread = self.run_watcher(self.handler(FakeSchedule([True, True, False])))
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.runner.history_calls, 2)

    def test_t2_loop_survives_exception(self):
        seed(Store(self.state), IDS[:1])
        calls = []

        def flaky(store, imsg):
            calls.append(1)
            if len(calls) == 1:
                raise KeyError("malformed ledger item")
            return 0

        with mock.patch.object(mairon_chat, "poll_tick", flaky):
            thread = self.run_watcher(self.handler(FakeSchedule([True, True, False])))
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(calls), 2)

    def test_t2_stop_watcher_wakes_schedule(self):
        handler = self.handler(PollSchedule())
        thread = self.run_watcher(handler)
        thread.join(0.1)
        self.assertTrue(thread.is_alive())
        handler.stop_watcher()
        thread.join(1)
        self.assertFalse(thread.is_alive())

    def test_t2_stop_before_watcher_waits(self):
        handler = self.handler(PollSchedule())
        handler.stop_watcher()
        thread = self.run_watcher(handler)
        thread.join(1)
        self.assertFalse(thread.is_alive())

    def test_t2_tick_match_kicks(self):
        seed(Store(self.state), IDS[:1])
        self.runner.replies[IDS[0]] = (0, "answer")
        schedule = FakeSchedule([True, True, False])
        self.run_watcher(self.handler(schedule)).join(2)
        self.assertEqual(schedule.kicks, 1)  # second tick has nothing to match

    def test_t2_no_match_no_kick(self):
        seed(Store(self.state), IDS[:1])
        schedule = FakeSchedule([True, False])
        self.run_watcher(self.handler(schedule)).join(2)
        self.assertEqual(schedule.kicks, 0)

    def test_t2_history_error_after_indexed_match_still_kicks(self):
        # Real-runner shape: poll_tick returns the indexed count although history fails.
        seed(Store(self.state), IDS[:2])
        schedule = FakeSchedule([True, False])
        calls = []

        def partial(store, imsg):
            calls.append(1)
            return 1

        with mock.patch.object(mairon_chat, "poll_tick", partial):
            self.run_watcher(self.handler(schedule)).join(2)
        self.assertEqual(schedule.kicks, 1)


class Relay:
    def __init__(self, test, runner, schedule):
        self.state = Path(tempfile.mkdtemp())
        test.addCleanup(lambda: __import__("shutil").rmtree(self.state))
        self.handler = create_handler(self.state, TOKEN, PEER, runner, schedule=schedule)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        test.addCleanup(self.server.server_close)
        test.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/chat"

    def post(self, body):
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)


class SendTests(unittest.TestCase):
    def test_t3_send_accepted_kicks_after_commit(self):
        states = []
        relay_box = []

        class Spy(FakeSchedule):
            def kick(self):
                states.append(Store(relay_box[0].state).snapshot()["instinct:" + IDS[0]]["state"])
                super().kick()

        schedule = Spy()
        relay = Relay(self, FakeRunner(), schedule)
        relay_box.append(relay)
        status, body = relay.post({"op": "send", "id": IDS[0], "text": "Synthetic"})
        self.assertEqual((status, body["state"]), (200, "pending"))
        self.assertEqual((schedule.kicks, states), (1, ["pending"]))

    def test_t3_send_uncertain_kicks(self):
        runner = FakeRunner()
        runner.fail_send = True
        schedule = FakeSchedule()
        relay = Relay(self, runner, schedule)
        status, body = relay.post({"op": "send", "id": IDS[0], "text": "Synthetic"})
        self.assertEqual((status, body["state"]), (200, "uncertain"))
        self.assertEqual(schedule.kicks, 1)

    def test_t3_send_unexpected_error_still_kicks(self):
        schedule = FakeSchedule()
        relay = Relay(self, FakeRunner(), schedule)
        with mock.patch.object(Imessage, "send", side_effect=ValueError("bad upload")):
            status, _ = relay.post({"op": "send", "id": IDS[0], "text": "Synthetic"})
        self.assertEqual(status, 400)
        self.assertEqual(schedule.kicks, 1)

    # Pin (passes before the change): a request rejected before dispatch is not activity.
    def test_t3_pin_send_not_dispatched_no_kick(self):
        schedule = FakeSchedule()
        relay = Relay(self, FakeRunner(), schedule)
        status, _ = relay.post({"op": "send", "id": IDS[0], "text": ""})
        self.assertEqual(status, 400)
        self.assertEqual(schedule.kicks, 0)

    # Pin (passes before the change): the status op is not activity.
    def test_t3_pin_status_never_kicks(self):
        schedule = FakeSchedule()
        relay = Relay(self, FakeRunner(), schedule)
        relay.post({"op": "send", "id": IDS[0], "text": "Synthetic"})
        schedule.kicks = 0
        status, body = relay.post({"op": "status", "id": IDS[0]})
        self.assertEqual((status, body["state"]), (200, "pending"))
        self.assertEqual(schedule.kicks, 0)

    def test_t3_status_background_does_no_history_read(self):
        runner = FakeRunner()
        relay = Relay(self, runner, FakeSchedule())
        relay.post({"op": "send", "id": IDS[0], "text": "Synthetic"})
        # create_handler(background=True) is how main() runs the live service.
        state = relay.state
        handler = create_handler(
            state, TOKEN, PEER, runner, background=True, schedule=FakeSchedule()
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        relay.url = f"http://127.0.0.1:{server.server_port}/v1/chat"
        before = runner.history_calls
        for _ in range(3):
            self.assertEqual(relay.post({"op": "status", "id": IDS[0]})[0], 200)
        self.assertEqual(runner.history_calls, before)


class Clock:
    now = 0.0


class SimEvent:
    """Virtual-time event: wait() advances the clock instead of sleeping."""

    def __init__(self, clock, window):
        self.clock, self.window, self.flag, self.schedule = clock, window, False, None

    def wait(self, timeout=None):
        if self.flag:
            return True
        self.clock.now += timeout
        if self.clock.now > self.window:
            self.schedule.stop()
        return self.flag

    def set(self):
        self.flag = True

    def clear(self):
        self.flag = False

    def is_set(self):
        return self.flag


class SimulationTests(unittest.TestCase):
    def simulate(self, window, send=None, replies=None, stuck=0, fail_send=False):
        clock = Clock()
        runner = FakeRunner(clock=lambda: clock.now)
        runner.fail_send = fail_send
        event = SimEvent(clock, window)
        schedule = PollSchedule(event=event)
        event.schedule = schedule
        relay = Relay(self, runner, schedule)
        seed(Store(relay.state), IDS[:stuck])
        if send:
            status, body = relay.post({"op": "send", "id": send, "text": "Synthetic"})
            self.assertEqual(status, 200)
            runner.replies.update(replies or {})
        with mock.patch.object(sys, "stderr"):
            thread = threading.Thread(target=relay.handler.watch_replies, daemon=True)
            thread.start()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        return runner, Store(relay.state).snapshot()

    def test_t4_idle_stuck_turns_20min(self):
        runner, _ = self.simulate(1200, stuck=3)
        # Checks at 5, 15, 35, 75, 155, 315, 615, 915.
        self.assertEqual(runner.history_calls, 8)

    def test_t4_send_then_reply_at_100s(self):
        runner, ledger = self.simulate(400, send=IDS[0], replies={IDS[0]: (100, "answer")})
        self.assertEqual(runner.first_seen[IDS[0]], 155)
        self.assertEqual(runner.history_calls, 5)
        self.assertEqual(ledger["instinct:" + IDS[0]]["state"], "replied")

    def test_t4_late_reply_after_ladder(self):
        runner, ledger = self.simulate(700, send=IDS[0], replies={IDS[0]: (400, "answer")})
        self.assertEqual(runner.first_seen[IDS[0]], 615)
        self.assertEqual(ledger["instinct:" + IDS[0]]["reply"], "answer")

    def test_t4_uncertain_send_polled(self):
        runner, ledger = self.simulate(
            100, send=IDS[0], replies={IDS[0]: (20, "answer")}, fail_send=True
        )
        self.assertEqual(runner.first_seen[IDS[0]], 35)
        self.assertEqual(ledger["instinct:" + IDS[0]]["state"], "replied")

    def test_t4_reply_to_stuck_turn_found_next_tick_after_match_resets_ladder(self):
        # A match kicks: after the match at 155 the ladder restarts at 5 s.
        runner, _ = self.simulate(
            400, send=IDS[0], replies={IDS[0]: (100, "a")}, stuck=0
        )
        self.assertEqual(runner.history_calls, 5)


class ImportTests(unittest.TestCase):
    def run_python(self, code, cwd):
        return subprocess.run(
            [sys.executable, "-I", "-c", code], cwd=cwd, capture_output=True, text=True
        )

    def test_t2_dual_import(self):
        root = Path(__file__).parents[1]
        package = self.run_python(
            "import sys; sys.path.insert(0, '.'); import scripts.mairon_chat as m; assert m.PollSchedule.LADDER[0] == 5", root
        )
        self.assertEqual(package.returncode, 0, package.stderr)
        # -I drops the cwd from sys.path, so name the scripts dir explicitly.
        bare = self.run_python(
            "import sys; sys.path.insert(0, 'scripts'); import mairon_chat as m;"
            " assert m.PollSchedule.LADDER[0] == 5",
            root,
        )
        self.assertEqual(bare.returncode, 0, bare.stderr)

    def test_t2_replay_reloads_poll_module(self):
        import types

        sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
        import mairon_chat_replay

        names = ("mairon_chat", "mairon_poll", "mairon_routing", "mairon_upload", "mairon_thread")
        saved = {name: sys.modules.get(name) for name in names}
        stale = types.ModuleType("mairon_poll")
        stale.PollSchedule = object()
        sys.modules["mairon_poll"] = stale
        # Each replayed revision must also get its own thread reader.
        stale_thread = types.ModuleType("mairon_thread")
        sys.modules["mairon_thread"] = stale_thread
        try:
            module = mairon_chat_replay.load(Path(__file__).parents[1] / "scripts")
            self.assertIsNot(module.PollSchedule, stale.PollSchedule)
            self.assertIsNot(sys.modules.get("mairon_thread"), stale_thread)
        finally:
            for name, original in saved.items():
                if original is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = original


if __name__ == "__main__":
    unittest.main()
