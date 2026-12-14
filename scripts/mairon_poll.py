"""Reply-poll schedule: a fast ladder after activity, a slow steady state otherwise."""
import threading


class PollSchedule:
    LADDER = (5, 10, 20, 40, 80, 160)
    STEADY = 300

    def __init__(self, ladder=LADDER, steady=STEADY, event=None):
        if not ladder or any(delay <= 0 for delay in (*ladder, steady)):
            raise ValueError("poll delays must be positive")
        self.ladder, self.steady = tuple(ladder), steady
        self.event = event or threading.Event()
        self.lock = threading.Lock()
        self.step, self.stopped = 0, False

    def next_delay(self):
        return self.ladder[self.step] if self.step < len(self.ladder) else self.steady

    def kick(self):
        """Activity: restart the ladder. Never causes a tick by itself."""
        with self.lock:
            self.step = 0
            self.event.set()

    def stop(self):
        with self.lock:
            self.stopped = True
            self.event.set()

    def wait(self):
        """Block until a tick is due (True) or the schedule is stopped (False)."""
        while True:
            with self.lock:
                if self.stopped:
                    return False
                delay = self.next_delay()
                self.event.clear()
            self.event.wait(delay)
            with self.lock:
                if self.stopped:
                    return False
                if not self.event.is_set():
                    self.step += 1
                    return True
