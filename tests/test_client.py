import io
import json
import unittest
import uuid
from unittest.mock import patch
from urllib import error

from copytrader.client import EtoroClient, EtoroError, new_reference_id


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def http_error(code, payload, headers=None):
    return error.HTTPError("https://public-api.etoro.com", code, "err", hdrs=headers or {}, fp=io.BytesIO(json.dumps(payload).encode("utf-8")))


class ClientTest(unittest.TestCase):
    def make_client(self, env="demo"):
        self.calls = []
        self.sleeps = []

        def fake_urlopen(req, timeout=None):
            self.calls.append(req)
            item = self.responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return FakeResponse(item)

        client = EtoroClient("api-key", "user-key", env=env, sleeper=self.sleeps.append)
        self.patcher = patch("copytrader.client.request.urlopen", side_effect=fake_urlopen)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.responses = []
        return client

    @staticmethod
    def headers(req):
        return {k.lower(): v for k, v in req.headers.items()}

    @staticmethod
    def body(req):
        return json.loads(req.data.decode("utf-8"))

    def test_rankings_headers_and_query(self):
        client = self.make_client()
        self.responses = [{"results": []}]
        client.rankings(period="CurrYear", sort="-gain", popularInvestor=True, riskScoreMax=6)
        req = self.calls[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertIn("/api/v2/portfolios/rankings?", req.full_url)
        self.assertIn("period=CurrYear", req.full_url)
        self.assertIn("sort=-gain", req.full_url)
        self.assertIn("pageSize=20", req.full_url)
        self.assertIn("riskScoreMax=6", req.full_url)
        self.assertIn("popularInvestor=true", req.full_url)
        headers = self.headers(req)
        self.assertEqual(headers["x-api-key"], "api-key")
        self.assertEqual(headers["x-user-key"], "user-key")
        self.assertNotIn("python-urllib", headers["user-agent"].lower())
        uuid.UUID(headers["x-request-id"])

    def test_each_request_gets_a_new_request_id(self):
        client = self.make_client()
        self.responses = [{"results": []}, {"results": []}]
        client.rankings()
        client.rankings()
        first = self.headers(self.calls[0])["x-request-id"]
        second = self.headers(self.calls[1])["x-request-id"]
        self.assertNotEqual(first, second)

    def test_start_copy_demo_payload(self):
        client = self.make_client("demo")
        self.responses = [{"token": "abc"}]
        client.start_copy(25, "ct-ref1", parent_username="topguy")
        req = self.calls[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertTrue(req.full_url.endswith("/api/v2/trading/copy/demo"))
        self.assertEqual(self.headers(req)["content-type"], "application/json")
        self.assertEqual(
            self.body(req),
            {"amount": 25.0, "referenceID": "ct-ref1", "parentUsername": "topguy"},
        )

    def test_start_copy_real_path_with_cid_and_stop_loss(self):
        client = self.make_client("real")
        self.responses = [{}]
        client.start_copy(50, "ct-ref2", parent_cid=1234, mirror_sl_pct=20)
        req = self.calls[0]
        self.assertTrue(req.full_url.endswith("/api/v2/trading/copy"))
        self.assertEqual(self.body(req)["parentCID"], 1234)
        self.assertEqual(self.body(req)["mirrorSLPercentage"], 20.0)

    def test_start_copy_requires_exactly_one_identity(self):
        client = self.make_client()
        with self.assertRaises(ValueError):
            client.start_copy(25, "ref")
        with self.assertRaises(ValueError):
            client.start_copy(25, "ref", parent_cid=1, parent_username="x")

    def test_eligibility_payload_and_path(self):
        client = self.make_client("demo")
        self.responses = [{"isSuccess": True}]
        client.eligibility(30, parent_username="topguy")
        req = self.calls[0]
        self.assertTrue(req.full_url.endswith("/api/v2/trading/copy/demo/eligibility"))
        self.assertEqual(self.body(req), {"amount": 30.0, "parentUsername": "topguy"})

    def test_close_copy_payload(self):
        client = self.make_client("real")
        self.responses = [{"token": "t"}]
        client.close_copy(mirror_id=424242, unregister_type="Close")
        req = self.calls[0]
        self.assertTrue(req.full_url.endswith("/api/v2/trading/copy/close"))
        self.assertEqual(self.body(req), {"unregisterType": "Close", "mirrorID": 424242})

    def test_close_copy_by_username(self):
        client = self.make_client("demo")
        self.responses = [{"token": "t"}]
        client.close_copy(parent_username="topguy", unregister_type="Detach")
        req = self.calls[0]
        self.assertTrue(req.full_url.endswith("/api/v2/trading/copy/demo/close"))
        self.assertEqual(self.body(req), {"unregisterType": "Detach", "parentUsername": "topguy"})

    def test_copy_status_quotes_reference(self):
        client = self.make_client("demo")
        self.responses = [{}]
        client.copy_status("ct ref/1")
        self.assertTrue(self.calls[0].full_url.endswith("/api/v2/trading/copy/demo/ct%20ref%2F1"))

    def test_portfolio_paths(self):
        demo = self.make_client("demo")
        self.responses = [{}]
        demo.portfolio()
        self.assertTrue(self.calls[0].full_url.endswith("/api/v1/trading/info/demo/portfolio"))
        real = self.make_client("real")
        self.responses = [{}]
        real.portfolio()
        self.assertTrue(self.calls[0].full_url.endswith("/api/v1/trading/info/portfolio"))

    def test_retry_on_rate_limit(self):
        client = self.make_client()
        self.responses = [http_error(429, {"error": "slow down"}, {"Retry-After": "3"}), {"results": []}]
        result = client.rankings()
        self.assertEqual(result, {"results": []})
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.sleeps, [3.0])

    def test_retry_on_server_error(self):
        client = self.make_client()
        self.responses = [http_error(503, {"error": "indispo"}), {"results": []}]
        result = client.rankings()
        self.assertEqual(result, {"results": []})
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.sleeps), 1)

    def test_error_message_and_status(self):
        client = self.make_client()
        self.responses = [http_error(404, {"error": "Investor not found"})]
        with self.assertRaises(EtoroError) as ctx:
            client.eligibility(10, parent_username="inconnu")
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(str(ctx.exception), "Investor not found")

    def test_missing_keys_rejected(self):
        with self.assertRaises(ValueError):
            EtoroClient("", "user")
        with self.assertRaises(ValueError):
            EtoroClient("api", "user", env="autre")

    def test_reference_id_format(self):
        reference = new_reference_id()
        self.assertLessEqual(len(reference), 35)
        self.assertNotIn("/", reference)
        self.assertNotEqual(reference, new_reference_id())


if __name__ == "__main__":
    unittest.main()
