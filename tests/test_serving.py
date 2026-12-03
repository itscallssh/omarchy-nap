"""Apps other apps depend on (VPNs, proxies, local servers) stay awake."""
import os
import sys
import tempfile
import unittest
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="nap-serve-")
for _k in ("XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
    os.environ.setdefault(_k, os.path.join(_TMP, _k.lower()))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))
import napd  # noqa: E402

SS = """LISTEN 0 4096 127.0.0.1:10808 0.0.0.0:* users:(("xray",pid=500,fd=7))
LISTEN 0 4096 [::1]:9222 [::]:* users:(("chromium",pid=700,fd=30))
ESTAB 0 0 127.0.0.1:51234 127.0.0.1:10808 users:(("brave",pid=900,fd=40))
ESTAB 0 0 127.0.0.1:10808 127.0.0.1:51234 users:(("xray",pid=500,fd=9))
ESTAB 0 0 [::1]:40000 [::1]:9222 users:(("chromium",pid=701,fd=31))
ESTAB 0 0 192.168.1.5:40100 1.2.3.4:443 users:(("brave",pid=900,fd=41))
"""


class FakeCg:
    def __init__(self, pids):
        self._pids = pids

    def pids(self, cg):
        return self._pids[cg]


def daemon(pids):
    d = napd.Napd.__new__(napd.Napd)
    d.cfg = napd.sanitize_config({})
    d.cg = FakeCg(pids)
    d.clipboard_owner = None
    d.clock = lambda: 1000.0
    return d


def app(cg, klass):
    a = napd.App(cg)
    a.classes = [klass]
    a.napping = True  # skip the downloads check
    return a


class Serving(unittest.TestCase):
    def test_who_talks_to_whom(self):
        out = mock.Mock(stdout=SS.encode())
        with mock.patch.object(napd.subprocess, "run", return_value=out):
            served = napd.serving_pids()
        self.assertEqual(served[500], {900})
        self.assertEqual(served[700], {701})

    def test_proxy_in_use_stays_awake_but_self_talk_does_not(self):
        out = mock.Mock(stdout=SS.encode())
        with mock.patch.object(napd.subprocess, "run", return_value=out):
            signals = {"serving": napd.serving_pids()}
        d = daemon({"/v2rayn": [499, 500], "/chromium": [700, 701]})
        with mock.patch.object(napd, "comm_of", return_value="python3"), \
                mock.patch.object(napd, "holds_tun", return_value=False), \
                mock.patch.object(napd, "uses_camera", return_value=False):
            proxy = app("/v2rayn", "v2rayN")
            self.assertEqual(d.keep_awake_reason(proxy, signals), "serving")
            # Ten minutes on, nobody connected since: it may nap again.
            d.clock = lambda: 1000.0 + napd.SERVING_HOLD_S + 1
            self.assertEqual(d.keep_awake_reason(proxy, {"serving": {}}), "")
            d.clock = lambda: 1000.0
            self.assertEqual(d.keep_awake_reason(app("/chromium", "chromium"), signals), "")

    def test_vpn_core_and_tun_stay_awake_even_idle(self):
        d = daemon({"/v2rayn": [499, 500], "/vpn": [600]})
        comms = {499: "v2rayN", 500: "xray", 600: "my-vpn"}
        with mock.patch.object(napd, "comm_of", side_effect=lambda p: comms.get(p, "")), \
                mock.patch.object(napd, "holds_tun", side_effect=lambda p: p == 600), \
                mock.patch.object(napd, "uses_camera", return_value=False):
            self.assertEqual(d.keep_awake_reason(app("/v2rayn", "v2rayN"), {}), "serving")
            self.assertEqual(d.keep_awake_reason(app("/vpn", "MyVPN"), {}), "serving")
            d.cfg["keepAwake"]["serving"] = False
            self.assertEqual(d.keep_awake_reason(app("/vpn", "MyVPN"), {}), "")

    def test_holds_tun_on_a_plain_process(self):
        self.assertFalse(napd.holds_tun(os.getpid()))
        self.assertFalse(napd.holds_tun(999999999))

    def test_old_configs_get_the_new_switch(self):
        cfg = napd.sanitize_config({"keepAwake": {"audio": False}})
        self.assertTrue(cfg["keepAwake"]["serving"])
        self.assertFalse(cfg["keepAwake"]["audio"])


if __name__ == "__main__":
    unittest.main()
