import sys, unittest
sys.path.insert(0, "smartstock-runner-stage") if False else None
from smartstock.process_runner_wiring import ProcessRunner, ProcessRunnerError

CFG = {"smartstock_process_runner": {"enabled": True, "poll_interval_seconds": 0.1, "max_wait_seconds": 1}}

class Lifecycle:
    def __init__(self, fail=False): self.fail=fail; self.started=0; self.stopped=0
    def start(self, app, config, handlers):
        self.started+=1
        return {"ok": False, "error": "x"} if self.fail else {"ok": True}
    def stop(self): self.stopped+=1; return {"ok": True}

class Signals:
    def __init__(self, fail=False, stopped_after=0):
        self.fail=fail; self.installed=0; self.uninstalled=0; self.polls=0; self.stopped_after=stopped_after
    def install(self):
        if self.fail: raise RuntimeError("secret path /etc")
        self.installed+=1
    def uninstall(self): self.uninstalled+=1
    def status(self):
        self.polls+=1
        return {"state": "stopped" if self.polls>self.stopped_after else "installed"}

def runner(cfg=CFG, life=None, sig=None, main=True):
    return ProcessRunner(lambda: cfg, life or Lifecycle(), sig or Signals(),
                         sleeper=lambda s: None, is_main_thread=lambda: main)

class Tests(unittest.TestCase):
    def test_serve_success_cleans_up(self):
        life, sig = Lifecycle(), Signals()
        self.assertEqual(runner(life=life, sig=sig).run(object(), {}, serve=lambda: 0), 0)
        self.assertEqual((life.started, life.stopped, sig.installed, sig.uninstalled), (1,1,1,1))
    def test_serve_exit_code_and_failure(self):
        self.assertEqual(runner().run(None, {}, serve=lambda: 7), 7)
        def boom(): raise RuntimeError("secret")
        r=runner(); self.assertEqual(r.run(None, {}, serve=boom), 1)
        self.assertNotIn("secret", str(r.status()))
    def test_wait_until_signal_stopped(self):
        sig=Signals(stopped_after=2)
        self.assertEqual(runner(sig=sig).run(None, {}), 0)
    def test_wait_timeout(self):
        sig=Signals(stopped_after=999)
        r=runner(sig=sig); self.assertEqual(r.run(None, {}), 1)
        self.assertEqual(r.status()["counts"]["waits_timed_out"], 1)
    def test_start_failure_installs_nothing(self):
        sig=Signals()
        self.assertEqual(runner(life=Lifecycle(fail=True), sig=sig).run(None, {}), 1)
        self.assertEqual(sig.installed, 0)
    def test_signal_failure_rolls_back(self):
        life=Lifecycle()
        self.assertEqual(runner(life=life, sig=Signals(fail=True)).run(None, {}), 1)
        self.assertEqual(life.stopped, 1)
    def test_fail_closed_config(self):
        for cfg in [{}, {"smartstock_process_runner":{"enabled":1}},
                    {"smartstock_process_runner":{"enabled":True,"bogus":1}},
                    {"smartstock_process_runner":{"enabled":True,"poll_interval_seconds":True}},
                    {"smartstock_process_runner":{"enabled":True,"max_wait_seconds":999999}}]:
            with self.assertRaises(ProcessRunnerError): runner(cfg=cfg).run(None, {})
    def test_main_thread_required(self):
        life=Lifecycle()
        self.assertEqual(runner(life=life, main=False).run(None, {}), 1)
        self.assertEqual(life.started, 0)
    def test_exactly_once_and_status(self):
        r=runner(); r.run(None, {}, serve=lambda: None)
        with self.assertRaises(ProcessRunnerError): r.run(None, {})
        self.assertTrue(r.status()["human_acceptance_required"])

if __name__ == "__main__": unittest.main()
