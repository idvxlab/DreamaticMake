"""Offline page fixtures and a fake JSONL helper. No browser or network."""
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from zhizao import m2_browser, m2_discovery, m2_order, m2_resources
from zhizao.m2_desktop_guard import classify, Recovery, MESSAGES, HARD_STOPS, PLATFORM_STOPS


def label(name, role=50020, product=""):
    return SimpleNamespace(name=name, role=role, product=product)


class DesktopGuard(unittest.TestCase):

    def test_public_pages_and_nonblocking_header(self):
        promos = [label("你好，请登录"), label("扫码登录领优惠券"), label("扫码登录设备 支持密码登录"),
                  label("账号异常", role=50004), label("安全验证", product="123")]
        for url, site, expected in (
            ("https://www.jd.com/", "JD", "home"),
            ("https://search.jd.com/Search?keyword=adapter", "JD", "results"),
            ("https://item.jd.com/321.html?sku=40", "JD", "detail"),
            ("https://item.jd.com/product/12345678901234567890_x.html", "JD", "detail"),
            ("https://www.taobao.com/", "Taobao", "home"),
            ("https://s.taobao.com/search?q=shaft", "Taobao", "results"),
            ("https://item.taobao.com/item.htm?id=123&skuId=7", "Taobao", "detail"),
            ("https://detail.tmall.com/item.htm?id=123", "Taobao", "detail"),
        ):
            with self.subTest(url=url):
                self.assertEqual(classify(url, promos, site), expected)

    def test_nonpublic_routes_never_resume(self):
        for url in ("https://item.jd.com.evil.test/321.html", "https://foo@www.jd.com",
                    "https://www.jd.com:444/", "https://[broken/", "https://www.jd.com\\@evil.test/",
                    "http://item.jd.com/321.html", "https://www.taobao.com/", "file:///tmp/a"):
            self.assertEqual(classify(url, [label("请先登录")]), "unknown_origin")
        for url in ("https://www.jd.com/cart", "https://item.jd.com/123.html?add_cart=1",
                    "https://item.jd.com/12.html#payment", "https://item.jd.com/1.html?redirect-url=x",
                    "https://search.jd.com/start?keyword=abc"):
            self.assertEqual(classify(url, []), "unknown_page")
        self.assertEqual(classify("https://item.taobao.com/item.htm?id=2&id=3", [], "Taobao"), "unknown_page")

    def test_login_and_restriction_precedence(self):
        for site, home, login, verify in (
            ("JD", "https://www.jd.com/", "https://passport.jd.com/login", "https://cfe.m.jd.com/captcha"),
            ("Taobao", "https://www.taobao.com/", "https://login.taobao.com/", "https://sec.taobao.com/"),
        ):
            with self.subTest(site=site):
                self.assertEqual(classify(login, [], site), "signin")
                self.assertEqual(classify(verify, [], site), "verification")
                self.assertEqual(classify(home, [label("扫码登录")], site), "signin")
                self.assertEqual(classify(home, [label("请拖动下方滑块完成验证")], site), "verification")
                self.assertEqual(classify(login, [label("当前页面异常，请刷新或切换账户试试")], site), "page_error")
                for warning in ("当前账号已被限制登录", "帐 户出现异常", "账号存在安全风险", "账号已被冻结"):
                    self.assertEqual(classify(login, [label("扫码登录"), label(warning)], site), "account_abnormal")
                self.assertEqual(classify(verify, [label("账号"), label("异常")], site), "account_abnormal")
                for warning in ("访问受限", "当前网络环境存在风险", "请求过于频繁", "Access denied"):
                    self.assertEqual(classify(home, [label(warning)], site), "restricted")

    def test_automatic_return_needs_stable_original_page(self):
        gate = Recovery("results", max_polls=10)
        self.assertEqual(gate.observe("signin"), "handoff")
        self.assertEqual(gate.observe("verification"), "handoff")
        self.assertEqual(gate.observe("results", ready=False), "wait")
        self.assertEqual(gate.observe("results"), "wait")
        self.assertEqual(gate.observe("unknown_page"), "wait")
        self.assertEqual(gate.observe("results"), "wait")
        self.assertEqual(gate.observe("results"), "continue")
        self.assertEqual(gate.events, ["signin", "verification", "loading", "unknown_page", "resumed"])

    def test_focus_and_wrong_target_need_manual_confirmation(self):
        for reason in ("user_input", "focus_changed", "target_changed"):
            gate = Recovery("detail")
            self.assertEqual(gate.observe(reason), "handoff")
            self.assertEqual(gate.observe("detail", manual=True, same_target=False), "handoff")
            self.assertEqual(gate.observe("detail"), "handoff")
            self.assertEqual(gate.observe("detail", manual=True), "wait")
            self.assertEqual(gate.observe("detail"), "continue")

    def test_latched_and_bounded(self):
        for code in HARD_STOPS:
            gate = Recovery("results")
            self.assertEqual(gate.observe(code), "stop")
            self.assertEqual(gate.observe("results", manual=True), "stop")
            self.assertEqual(gate.reason, code)
        gate = Recovery("home", max_polls=2)
        self.assertEqual([gate.observe("signin") for _ in range(3)], ["handoff", "handoff", "stop"])
        self.assertEqual(gate.events, ["signin", "timeout"])
        for args in [("signin", 3), ("home", 0), ("home", True)]:
            with self.assertRaises(ValueError):
                Recovery(*args)


class SessionStop(unittest.TestCase):

    def test_blocked_receipts_are_preserved_and_cannot_invoke_model(self):
        for reason in PLATFORM_STOPS:
            row = {"platform":"JD", "discovery":True, "query":"shaft"}
            blocked = dict(platform="JD", query="shaft", status=reason,
                           candidates=[{"title":"private text"}], raw="never store")
            receipt = m2_browser._result(blocked, row)
            self.assertEqual(receipt["candidates"], [])
            self.assertNotIn("raw", receipt)
            with patch.object(m2_discovery, "_probe", return_value=blocked):
                self.assertEqual(m2_discovery.market("JD", "shaft"),
                                 {"status":"blocked", "reason":reason, "results":[]})
            self.assertEqual(m2_resources._problem("blocked", reason, None)[2], MESSAGES[reason])
            self.assertEqual(m2_order.search_interruption({"study_mode":True, "trace":[{"reason":reason}]}),
                             MESSAGES[reason])
            gate = Mock()
            driver = m2_browser._Browser(lambda: None, gate)
            driver.process = Mock(stdin=BytesIO())
            driver.reader = Mock()
            for event in (dict(event="gate", platform="JD", reason=reason),
                          dict(event="result", result=blocked)):
                driver.messages.put(json.dumps(event).encode() + b"\n")
            self.assertEqual(driver.probe(row), receipt)
            self.assertEqual(driver.probe(dict(row, query="new query")), {"status":reason})
            self.assertEqual(len(driver.process.stdin.getvalue().splitlines()), 1)
            gate.assert_called_once_with(row, reason)
            self.assertNotIn("Taobao", driver.platform_stops)
            driver.close()

    def test_followup_frame_after_restriction_is_rejected(self):
        driver = m2_browser._Browser(lambda: None, Mock())
        driver.process = Mock(stdin=BytesIO())
        driver.reader = Mock()
        for event in (dict(event="gate", platform="JD", reason="restricted"),
                      dict(event="vision", platform="JD", stage="focus", png="private")):
            driver.messages.put(json.dumps(event).encode() + b"\n")
        with patch.object(driver, "_vision") as vision:
            self.assertEqual(driver.probe(dict(platform="JD", query="axis")), {"status":"restricted"})
            vision.assert_not_called()
        self.assertTrue(driver.closed)


if __name__ == "__main__":
    unittest.main()
