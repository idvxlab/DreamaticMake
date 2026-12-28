"""Distinguish explicit limits on technical lookups from channel preferences."""
from unittest import TestCase

from zhizao.m2_study_sources import _ONLY


class SourceScope(TestCase):
    def test_explicit_platform_limits(self):
        for text in (
            "采购仅限京东", "限京东", "采购只能在京东搜", "请只通过京东下单", "只想在京东买",
            "只做京东站内检索", "只允许在京东选购", "采购先只用淘宝", "仅限于天猫",
            "请只在淘宝选购零件", "采购平台改为仅在京东检索，保留当前物料要求",
            "只查京东", "仅在淘宝", "仅用 JD 检索", "仅用JD查", "JD only", "only on Taobao", "采购JD only就行",
            # The procurement caller handles its own synthetic continuation when it has the original request.
            "仅在京东继续采购", "仅在京东、淘宝继续采购，指定 ABC",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(_ONLY.search(text))

    def test_outside_sources_forbidden(self):
        for text in (
            "禁止访问第三方网站", "不查厂商信息", "不要搜外站", "不要查厂家官网", "不要访问外网",
            "不用再查其他网站", "请别去站外搜索", "无需浏览外部网页", "厂商资料不需要再查询官网",
            "不访问京东以外的网站", "京东之外的其他平台都不要用", "淘宝以外的一律禁止", "勿搜外站",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(_ONLY.search(text))

    def test_preference_and_unrelated_limits(self):
        for text in (
            "优先京东，也可以查厂商资料", "只要京东能买到就行", "不限于京东", "不仅限于淘宝",
            "不只在京东查", "不要只在京东查", "采购范围不限定在京东", "不使用京东", "淘宝找货，厂家查参数",
            "电压仅限于 5V，京东选型", "只买一个，京东优先", "不用焊接，可以查厂家数据",
            "机械限位在电商平台上能买到吗", "not only JD", "search only on JDK",
        ):
            with self.subTest(text=text):
                self.assertIsNone(_ONLY.search(text))
