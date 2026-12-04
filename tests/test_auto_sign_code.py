import asyncio
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from app.auto_sign import AutoSign
from app.providers.base import ProviderError, SignCodeRejectedError
from app.providers.chaoxing.sign import ChaoxingSign
from app.sign_code import generate_sign_code_sequence


class DummyStore:
    def __init__(self):
        self.data = {}

    def get(self, kind, key, default=None):
        return self.data.get((kind, key), default)

    def put(self, kind, key, value):
        self.data[(kind, key)] = value


class DummyResponse:
    def __init__(self, text):
        self.text = text


class FakeChaoxingSign(ChaoxingSign):
    def __init__(self, check_response, ajax_text="success"):
        self.account = {"name": "Tester"}
        self.uid = "1001"
        self.check_response = check_response
        self.ajax_text = ajax_text

    async def request(self, url, method="GET", *, params=None, data=None, raw=False, **kwargs):
        if url.endswith("/checkSignCode"):
            return self.check_response
        if url.endswith("/stuSignajax"):
            return DummyResponse(self.ajax_text)
        raise AssertionError(f"Unexpected url: {url}")


class FakeAutoSignProvider:
    def __init__(self, behavior):
        self.behavior = behavior
        self.submitted_codes = []

    async def sign_detail(self, active_id):
        return {"data": {"otherId": "5", "courseId": "c1", "classId": "cl1"}}

    async def active_info(self, active_id):
        return {"otherId": "5"}

    async def sign(self, course, active_id, kind="0", *, code="", **kwargs):
        self.submitted_codes.append(code)
        return self.behavior(code)


class FakeService:
    def __init__(self, provider, settings):
        self._provider = provider
        self._settings = settings
        self.store = DummyStore()

    def provider(self, account_id):
        return self._provider

    def settings(self, account_id, course):
        return self._settings


class TestSignCodeSequence(unittest.TestCase):
    def test_sequence_respects_order_and_disabled(self):
        now = datetime(2026, 12, 5, 10, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
        codes, current = generate_sign_code_sequence(
            {
                "mode": "date",
                "template": "{YYYY}{MM}{DD}",
                "timezone": "Asia/Shanghai",
                "shortcutOrder": [-1, 0, -2, 1],
                "disabledShortcuts": [1],
            },
            now=now,
        )
        self.assertEqual(codes, ["20261204", "20261205", "20261203"])
        self.assertEqual(current.date().isoformat(), "2026-12-05")

    def test_sequence_deduplicates_when_template_has_no_date(self):
        now = datetime(2026, 12, 5, 10, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
        codes, _ = generate_sign_code_sequence(
            {
                "mode": "date",
                "template": "{HH}{mm}",
                "timezone": "Asia/Shanghai",
                "shortcutOrder": [0, -1, 1, -2],
                "disabledShortcuts": [],
            },
            now=now,
        )
        self.assertEqual(codes, ["1030"])

    def test_sequence_raises_when_all_disabled(self):
        with self.assertRaises(ProviderError):
            generate_sign_code_sequence(
                {
                    "mode": "date",
                    "template": "{YYYY}{MM}{DD}",
                    "timezone": "Asia/Shanghai",
                    "shortcutOrder": [0, -1, 1, -2],
                    "disabledShortcuts": [0, -1, 1, -2],
                }
            )


class TestChaoxingSignRejection(unittest.TestCase):
    def test_check_sign_code_rejection_raises_sign_code_rejected_error(self):
        client = FakeChaoxingSign({"result": 0, "msg": "签到码错误"})
        with self.assertRaises(SignCodeRejectedError):
            asyncio.run(client.sign({"courseId": "c1"}, "a1", "5", code="20261205"))

    def test_check_sign_code_ended_raises_plain_provider_error(self):
        client = FakeChaoxingSign({"result": 0, "msg": "活动已结束"})
        with self.assertRaises(ProviderError) as ctx:
            asyncio.run(client.sign({"courseId": "c1"}, "a1", "5", code="20261205"))
        self.assertNotIsInstance(ctx.exception, SignCodeRejectedError)

    def test_stu_sign_ajax_code_rejection_raises_sign_code_rejected_error(self):
        client = FakeChaoxingSign({"result": 1}, ajax_text="签到码不正确")
        with self.assertRaises(SignCodeRejectedError):
            asyncio.run(client.sign({"courseId": "c1"}, "a1", "5", code="20261205"))

    def test_stu_sign_ajax_validate_raises_plain_provider_error(self):
        client = FakeChaoxingSign({"result": 1}, ajax_text="validate")
        with self.assertRaises(ProviderError) as ctx:
            asyncio.run(client.sign({"courseId": "c1"}, "a1", "5", code="20261205"))
        self.assertNotIsInstance(ctx.exception, SignCodeRejectedError)


class TestAutoSignCodeRetry(unittest.TestCase):
    def _entry(self):
        return {
            "account_id": "acc1",
            "account": "Tester",
            "course": {"courseId": "c1", "classId": "cl1"},
            "activeId": "a1",
            "title": "签到",
        }

    def _settings(self, order, disabled):
        return {
            "signCodeGenerator": {
                "mode": "date",
                "template": "{YYYY}{MM}{DD}",
                "timezone": "Asia/Shanghai",
                "shortcutOrder": order,
                "disabledShortcuts": disabled,
            }
        }

    def test_retries_next_date_code_in_configured_order(self):
        order = [-1, 0, -2, 1]
        disabled = [1]
        expected_codes, _ = generate_sign_code_sequence(self._settings(order, disabled)["signCodeGenerator"])

        def behavior(code):
            if code != expected_codes[2]:
                raise SignCodeRejectedError("签到码错误")
            return {"success": True, "message": "签到成功"}

        provider = FakeAutoSignProvider(behavior)
        auto_sign = AutoSign(FakeService(provider, self._settings(order, disabled)))
        result = asyncio.run(auto_sign._submit(self._entry()))
        self.assertEqual(result, {"success": True, "message": "签到成功"})
        self.assertEqual(provider.submitted_codes, expected_codes[:3])

    def test_stops_immediately_on_non_code_error(self):
        order = [0, -1, 1, -2]
        expected_codes, _ = generate_sign_code_sequence(self._settings(order, [])["signCodeGenerator"])

        def behavior(code):
            raise ProviderError("您已签到过了")

        provider = FakeAutoSignProvider(behavior)
        auto_sign = AutoSign(FakeService(provider, self._settings(order, [])))
        with self.assertRaises(ProviderError):
            asyncio.run(auto_sign._submit(self._entry()))
        self.assertEqual(provider.submitted_codes, expected_codes[:1])

    def test_raises_last_rejection_when_all_codes_fail(self):
        order = [0, -1, 1, -2]
        disabled = [1, -2]
        expected_codes, _ = generate_sign_code_sequence(self._settings(order, disabled)["signCodeGenerator"])

        def behavior(code):
            raise SignCodeRejectedError(f"拒绝:{code}")

        provider = FakeAutoSignProvider(behavior)
        auto_sign = AutoSign(FakeService(provider, self._settings(order, disabled)))
        with self.assertRaises(SignCodeRejectedError) as ctx:
            asyncio.run(auto_sign._submit(self._entry()))
        self.assertEqual(str(ctx.exception), f"拒绝:{expected_codes[-1]}")
        self.assertEqual(provider.submitted_codes, expected_codes)
