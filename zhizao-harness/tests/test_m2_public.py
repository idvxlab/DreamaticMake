"""Offline tests for anonymous document discovery, separate from verified specifications."""
from hashlib import sha256
from ipaddress import ip_address
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from zhizao import m2_public as public


URL = "https://docs.example.org/manual"
PROXY = {"https": "http://127.0.0.1:7897"}


def addresses(*ips):
    return [(None, None, None, None, (ip, 443)) for ip in ips]


class PublicRead(unittest.TestCase):
    def test_public_urls_and_private_inputs(self):
        self.assertEqual(URL, public.public_url("HTTPS://Docs.Example.Org:443/manual#page=3"))
        self.assertIn("/%E5%9B%BE", public.public_url("https://docs.example.org/图"))
        bad = ["file:///test", "http://example.org/", "https://localhost/", "https://host.local/",
               "https://docs.example.org:9001/path", "https://guest:pwd@docs.example.org/",
               "https://127.0.0.1/", "https://[::1]/", "https://0x7f.0.0.1/", "https://2130706433/",
               "https://127.0.0.1.nip.io@invalid.local/", "https://photos.example.org\\@docs.example.org",
               URL + "?access%5Ftoken=secret", URL + "?X-Amz-Signature=foo", URL + "?api_key=123",
               URL + "?secret=abc", URL + "?account=a%40b.net", URL + "%0d%0aX-Header:hi"]
        with patch.object(public, "fetch") as fetch:
            for url in bad:
                with self.subTest(url=url):
                    response = public.read(url)
                    self.assertEqual("blocked", response["status"])
                    self.assertNotIn("url", response)
            fetch.assert_not_called()

    def test_markets_require_the_dedicated_browser(self):
        with patch.object(public, "fetch") as fetch:
            for domain in ("jd.com", "search.jd.com", "item.jd.com", "s.taobao.com", "detail.tmall.com",
                           "www.amazon.com", "amazon.com.cn", "www.amazon.co.uk", "amzn.to", "3.cn", "tb.cn"):
                self.assertEqual("use_marketplace_browser", public.read("https://" + domain + "/")["reason"])
            fetch.assert_not_called()

    @patch.object(public, "getproxies", return_value={})
    @patch.object(public, "_request")
    @patch.object(public.socket, "getaddrinfo")
    def test_non_public_dns_and_mixed_answers(self, dns, request, proxies):
        for ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "198.18.0.1", "100.64.0.1",
                   "224.0.0.1", "0.0.0.0", "fe80::1", "fc00::1", "::1", "::ffff:127.0.0.1"):
            with self.subTest(ip=ip):
                dns.return_value = addresses("8.8.8.8", ip)
                self.assertEqual("non_public_address", public.read(URL)["reason"])
        request.assert_not_called()

    @patch.object(public, "getproxies", return_value={})
    @patch.object(public, "_request")
    @patch.object(public.socket, "getaddrinfo")
    def test_each_redirect_and_rebinding_are_checked(self, dns, request, proxies):
        dns.side_effect = [addresses("8.8.8.8"), addresses("127.0.0.1")]
        request.return_value = ("/next", "", b"")
        self.assertEqual("non_public_address", public.read(URL)["reason"])
        self.assertEqual(1, request.call_count)
        self.assertEqual("8.8.8.8", request.call_args.args[1])
        dns.side_effect = None
        dns.return_value = addresses("8.8.8.8")
        for redirect, reason in (("https://item.jd.com/p", "use_marketplace_browser"),
                                 (URL, "redirect_limit"), ("http://docs.example.org", "invalid_public_url")):
            request.return_value = (redirect, "", b"")
            self.assertEqual(reason, public.read(URL)["reason"])

    @patch.object(public, "getproxies", return_value=PROXY)
    @patch.object(public, "_request", return_value=(None, "text/plain", b"manual"))
    @patch.object(public.socket, "getaddrinfo", return_value=addresses("198.18.0.8"))
    @patch.object(public, "_vpn_addresses")
    def test_vpn_does_not_create_a_private_network_exception(self, resolve, dns, request, proxies):
        resolve.return_value = [ip_address("10.0.0.8")]
        self.assertEqual("blocked", public.read(URL)["status"])
        request.assert_not_called()
        resolve.return_value = [ip_address("8.8.8.8")]
        self.assertEqual(b"manual", public.fetch(URL)[2])
        self.assertEqual("8.8.8.8", request.call_args.args[1])
        proxies.return_value = {"https": "http://user:pwd@proxy.example.org:8080"}
        self.assertEqual("unsupported_proxy", public.read(URL)["reason"])
        self.assertEqual(1, request.call_count)

    @patch.object(public.ssl, "create_default_context")
    @patch.object(public, "HTTPConnection")
    def test_pin_original_host_and_bound_response(self, connection, tls):
        c = connection.return_value
        response = c.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.getheader.side_effect = lambda name, default=None: default
        response.read1.side_effect = [b"12345"]
        with self.assertRaisesRegex(ValueError, "source_too_large"):
            public._request(urlsplit(URL), "8.8.8.8", urlsplit(PROXY["https"]), 4, monotonic() + 3)
        c.set_tunnel.assert_called_once_with("8.8.8.8", 443)
        self.assertEqual("docs.example.org", tls.return_value.wrap_socket.call_args.kwargs["server_hostname"])
        self.assertNotIn("Cookie", c.request.call_args.kwargs["headers"])
        self.assertEqual("docs.example.org", c.request.call_args.kwargs["headers"]["Host"])
        c.close.assert_called_once()
        response.getheader.side_effect = lambda name, default=None: "99" if name == "Content-Length" else default
        response.read1.reset_mock()
        with self.assertRaisesRegex(ValueError, "source_too_large"):
            public._request(urlsplit(URL), "8.8.8.8", None, 4, monotonic() + 3)
        response.read1.assert_not_called()

    def test_extract_body_and_safe_links_without_promotion(self):
        html = ('<title>测试手册</title><script>evil()</script><style>irrelevant</style>'
                '<div hidden><div>conflict</div></div><p style="display: none">conflict</p>'
                '<a href="javascript:foo">unsafe href</a><a href="https://search.jd.com/">shop</a>'
                '<h1>装配</h1><table><tr><th>孔径</th><td>1.3 mm</td></tr></table>'
                '<a href="/sheet.pdf"><span>技术</span>数据</a><a href="/sheet.pdf">PDF</a>'
                '<a href="/other?token=secret">account</a>').encode("gb18030")
        with patch.object(public, "fetch", return_value=(URL, "text/html; charset=gb2312", html)) as fetch:
            r = public.read(URL)
            fetch.assert_called_once()
        self.assertEqual("ok", r["status"])
        self.assertEqual("测试手册", r["title"])
        self.assertIn("孔径 1.3 mm", r["text"])
        self.assertNotRegex(r["text"], "conflict|evil|irrelevant")
        self.assertEqual([{"url": "https://docs.example.org/sheet.pdf", "title": "技术数据"}], r["links"])
        self.assertEqual(sha256(html).hexdigest(), r["source_sha256"])
        self.assertEqual("unverified_public_text", r["scope"])
        self.assertNotIn("fields", r)

    def test_pagination_and_pdf_location(self):
        with patch.object(public, "fetch", return_value=(URL, "text/plain", b"x" * public._CHARS + b"end")):
            self.assertTrue(public.read(URL)["has_more"])
            second = public.read(URL, page=1)
            self.assertEqual("end", second["text"])
            self.assertFalse(second["has_more"])
            self.assertEqual("page_out_of_range", public.read(URL, page=2)["reason"])
        with patch.object(public, "fetch", return_value=(URL, "application/pdf", b"%PDF-1.7")), \
                patch.object(public, "_pdf", return_value=(3, "Sheet B", False)) as extract:
            result = public.read(URL, page=1)
            self.assertEqual("PDF p.2", result["locator"])
            self.assertEqual("Sheet B", result["text"])
            self.assertTrue(result["has_more"])
            extract.assert_called_once_with(b"%PDF-1.7", 1)
            extract.return_value = (3, "", False)
            self.assertEqual("no_extractable_text", public.read(URL)["reason"])

    def test_fail_closed(self):
        with patch.object(public, "fetch") as fetch:
            self.assertEqual("invalid_page", public.read(URL, page=-1)["reason"])
            fetch.assert_not_called()
            fetch.side_effect = TimeoutError("no message propagation")
            self.assertEqual("source_timeout", public.read(URL)["reason"])
            fetch.side_effect = None
            fetch.return_value = (URL, "application/octet-stream", b"binary")
            self.assertEqual("unsupported_content_type", public.read(URL)["reason"])
            fetch.return_value = (URL, "text/html", b"<title>Just a moment...</title>captcha")
            self.assertEqual("site_challenge", public.read(URL)["reason"])

    def test_resolver_stall_is_bounded(self):
        release = Event()
        with patch.object(public, "getproxies", return_value={}), \
                patch.object(public.socket, "getaddrinfo", side_effect=lambda *a, **kw: release.wait(1)):
            try:
                with self.assertRaises(TimeoutError):
                    public.fetch(URL, timeout=0.05)
            finally:
                release.set()


if __name__ == "__main__":
    unittest.main()
