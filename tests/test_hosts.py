"""0.9: one broker serves a Premiere panel and an After Effects panel side by side. A request's optional "host" picks
the panel ("ppro" when absent, so 0.8 clients work unchanged); "ae.*" actions belong to After Effects and every other
action to Premiere, and a mismatch is refused before anything is sent. The "host" key never reaches a panel (0.8
panels check their envelope). Each app has its own queue: a slow AE request does not hold a Premiere one.

    python -m unittest discover -s tests -p "test_hosts.py"
"""

import asyncio
import json
import time
import unittest
import uuid

import websockets

from helpers import Bridge, controller_hello, panel_hello, panel_pair

AE_PLUGIN_ID = "org.pproagentbridge.ae"


def ae_hello():
    return panel_hello(plugin=AE_PLUGIN_ID)


async def ae_panel(url, registered: asyncio.Event, stop: asyncio.Event, seen: list, delay=0.0):
    """An After Effects panel that answers every request with what it received (minus nothing), after `delay` s."""
    async with websockets.connect(url, open_timeout=5) as ws:
        first = await panel_pair(ws, ae_hello())
        assert first.get("event") == "registered", first
        registered.set()

        async def serve():
            async for raw in ws:
                msg = json.loads(raw)
                seen.append(msg)
                if delay:
                    await asyncio.sleep(delay)
                await ws.send(json.dumps({"id": msg["id"], "ok": True, "data": {"who": "ae", "got": msg}}))

        server = asyncio.create_task(serve())
        await stop.wait()
        server.cancel()


async def send(url, msg, timeout_s=10) -> dict:
    async with websockets.connect(url, open_timeout=5) as ws:
        await ws.send(controller_hello())
        msg = dict({"id": str(uuid.uuid4()), "params": {}, "timeoutSeconds": timeout_s}, **msg)
        await ws.send(json.dumps(msg))
        return json.loads(await asyncio.wait_for(ws.recv(), timeout_s + 10))


class AePanelCase(unittest.TestCase):
    """The fake (Premiere) panel registered by Bridge, plus an AE panel of the test's own."""

    broker_env = {}

    @classmethod
    def setUpClass(cls):
        cls.bridge = Bridge(broker_env=cls.broker_env)

    @classmethod
    def tearDownClass(cls):
        cls.bridge.stop()

    def with_ae(self, body, delay=0.0):
        async def run():
            registered, stop, seen = asyncio.Event(), asyncio.Event(), []
            panel = asyncio.create_task(ae_panel(self.bridge.url, registered, stop, seen, delay))
            await asyncio.wait_for(registered.wait(), 10)
            try:
                return await body(seen)
            finally:
                stop.set()
                await panel
        return asyncio.run(run())


class TwoHostsTest(AePanelCase):
    def test_each_request_reaches_its_own_panel_and_never_carries_host(self):
        async def body(seen):
            ae = await send(self.bridge.url, {"host": "ae", "action": "ae.ping"})
            pp = await send(self.bridge.url, {"action": "ping"})
            pp2 = await send(self.bridge.url, {"host": "ppro", "action": "ping"})
            return ae, pp, pp2, seen
        ae, pp, pp2, seen = self.with_ae(body)
        self.assertTrue(ae["ok"], ae)
        self.assertEqual(ae["data"]["who"], "ae")
        self.assertNotIn("host", ae["data"]["got"])
        self.assertEqual(len(seen), 1)
        for reply in (pp, pp2):
            self.assertTrue(reply["ok"], reply)
            self.assertTrue(reply["data"]["plugin"].startswith("fake-panel"), reply)

    def test_a_host_that_does_not_match_the_action_is_refused_unsent(self):
        async def body(seen):
            out = [await send(self.bridge.url, m) for m in (
                {"host": "ae", "action": "ping"},          # a Premiere action sent to AE
                {"host": "ppro", "action": "ae.ping"},     # an AE action sent to Premiere
                {"action": "ae.ping"},                     # an AE action without host: defaults to Premiere
                {"host": "photoshop", "action": "ping"},   # no such host
                {"host": ["ae"], "action": "ae.ping"})]    # not a string
            return out, list(seen)
        replies, seen = self.with_ae(body)
        for reply in replies:
            self.assertEqual((reply["ok"], reply["code"], reply["outcome"]), (False, "BAD_REQUEST", "not_committed"),
                             reply)
        self.assertIn("belongs to Premiere", replies[0]["error"])
        self.assertIn("belongs to After Effects", replies[1]["error"])
        self.assertIn("Unknown host", replies[3]["error"])
        self.assertEqual(seen, [])

    def test_without_an_ae_panel_an_ae_request_is_no_panel(self):
        reply = asyncio.run(send(self.bridge.url, {"host": "ae", "action": "ae.ping"}))
        self.assertEqual((reply["code"], reply["outcome"]), ("NO_PANEL", "not_committed"), reply)
        self.assertIn("After Effects", reply["error"])

    def test_a_slow_ae_request_does_not_hold_a_premiere_one(self):
        async def body(seen):
            slow = asyncio.create_task(send(self.bridge.url, {"host": "ae", "action": "ae.ping"}))
            await asyncio.sleep(0.3)
            t0 = time.monotonic()
            pp = await send(self.bridge.url, {"action": "ping"})
            took = time.monotonic() - t0
            return await slow, pp, took
        ae, pp, took = self.with_ae(body, delay=3.0)
        self.assertTrue(ae["ok"] and pp["ok"], (ae, pp))
        self.assertLess(took, 2.0)

    def test_a_second_live_ae_panel_is_refused_and_premiere_keeps_its_panel(self):
        async def body(seen):
            async with websockets.connect(self.bridge.url, open_timeout=5) as ws:
                notice = await panel_pair(ws, ae_hello())
            return notice, await send(self.bridge.url, {"action": "ping"})
        notice, pp = self.with_ae(body)
        self.assertEqual((notice.get("event"), notice.get("reason")), ("refused", "live_panel"), notice)
        self.assertTrue(pp["ok"], pp)


class StopIsNeverHeldBackTest(AePanelCase):
    """With the write limit used up, a write is refused but ae.render_stop still reaches After Effects."""

    broker_env = {"PPRO_WRITE_LIMIT": 2, "PPRO_WRITE_WINDOW": 60}

    def test_render_stop_passes_the_write_limit(self):
        async def body(seen):
            for _ in range(2):
                await send(self.bridge.url, {"host": "ae", "action": "ae.purge", "params": {"target": "IMAGE_CACHES"}})
            pause = await send(self.bridge.url, {"host": "ae", "action": "ae.render_pause", "params": {"pause": True}})
            stop = await send(self.bridge.url, {"host": "ae", "action": "ae.render_stop"})
            return pause, stop, [m["action"] for m in seen]
        pause, stop, actions = self.with_ae(body)
        self.assertEqual(pause["code"], "WRITE_LIMIT", pause)
        self.assertTrue(stop["ok"], stop)
        self.assertEqual(actions, ["ae.purge", "ae.purge", "ae.render_stop"])


if __name__ == "__main__":
    unittest.main()
