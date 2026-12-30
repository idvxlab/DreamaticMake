"""Offline scope checks only. The imported native module is an inert fixture."""
from unittest import TestCase
from urllib.parse import quote
from test_desktop_edge_scope import edge, tabs, Hold, ORIGINAL, PRIVATE, NEW, EXTRA

HOME="https://www.taobao.com/"
TERM="联轴器 软轴"
LIST="https://s.taobao.com/search?q="+quote(TERM)
ITEM="https://item.taobao.com/item.htm?id=2345"
NEW_TAB=tabs(NEW,(ORIGINAL,PRIVATE,NEW))


class DocumentContinuity(TestCase):
    def pending(self):
        scope=edge.Scope("Taobao",tabs(),HOME)
        scope.expect("results",TERM)
        path=[scope.start,scope.confirm(tabs(),LIST)]
        scope.expect("detail")
        return scope,path

    def landed(self,link=ITEM):
        scope,path=self.pending()
        path.append(scope.confirm(NEW_TAB,link))
        return scope,path

    def test_adds_default_and_tracking_before_confirming_a_landing(self):
        scope,path=self.pending()
        scope.check(NEW_TAB,ITEM,observing=True)
        for link in (ITEM+"&skuId=16",ITEM+"&skuId=16&spm=abc"):
            with self.assertRaisesRegex(Hold,"^no_document$"):
                scope.check(NEW_TAB,link,observing=True)
            self.assertEqual(scope.landing,(NEW,link))
            self.assertEqual(scope.current,path[-1])
        with self.assertRaisesRegex(Hold,"^edge_scope$"):
            scope.check(NEW_TAB,ITEM+"&skuId=16&spm=def",observing=True)
        self.assertEqual(scope.confirm(NEW_TAB,link),(NEW,link))

    def test_only_explicit_read_with_current_path_may_rebind_one_default(self):
        scope,path=self.landed()
        link=ITEM+"&skuId=16"
        for opts in (dict(),dict(observing=True),dict(observing=True,allow_default_sku=True),
                     dict(observing=True,refresh_path=path),dict(refresh_path=path,allow_default_sku=True),
                     dict(observing=True,refresh_path=path[:-1],allow_default_sku=True),
                     dict(observing=True,refresh_path=[scope.current],allow_default_sku=True)):
            with self.subTest(opts=opts),self.assertRaisesRegex(Hold,"^edge_scope$"):
                scope.check(NEW_TAB,link,**opts)
            self.assertEqual(path[-1],(NEW,ITEM))
            self.assertEqual(scope.current,path[-1])
        with self.assertRaisesRegex(Hold,"^no_document$"):
            scope.check(NEW_TAB,link,observing=True,refresh_path=path,allow_default_sku=True)
        self.assertEqual(path[-1],(NEW,link))
        self.assertEqual(scope.current,path[-1])
        self.assertEqual(scope.check(NEW_TAB,link),path[-1])
        for other in (ITEM,ITEM+"&skuId=78",link+"&seller=7",link+"&skuProperties=7"):
            with self.subTest(url=other),self.assertRaisesRegex(Hold,"^edge_scope$"):
                scope.check(NEW_TAB,other,observing=True,refresh_path=path,allow_default_sku=True)
            self.assertEqual(scope.current,path[-1])
            self.assertNotIn("https:",scope.stop_detail)
        second=link+"&spm=1"
        with self.assertRaisesRegex(Hold,"^no_document$"):
            scope.check(NEW_TAB,second,observing=True,refresh_path=path)
        scope.confirm(NEW_TAB,second)
        with self.assertRaisesRegex(Hold,"^edge_scope$"):
            scope.check(NEW_TAB,link,observing=True,refresh_path=path)
        self.assertEqual(scope.children[NEW],path[-2])
        scope.allow_return(path[-2],path)
        scope.finish_return(tabs(ORIGINAL,(ORIGINAL,PRIVATE,NEW)),path[-2])
        self.assertEqual(scope.current,path[-2])

    def test_explicit_switch_never_becomes_an_initial_default(self):
        scope,path=self.landed()
        scope.expect("variant")
        scope.confirm(NEW_TAB,ITEM)
        with self.assertRaisesRegex(Hold,"^edge_scope$"):
            scope.check(NEW_TAB,ITEM+"&skuId=5",observing=True,refresh_path=path,allow_default_sku=True)
        self.assertEqual(scope.current,path[-1])

    def test_only_the_uncommitted_landing_may_drop_a_placeholder(self):
        for blank in ("","undefined","null"):
            raw=ITEM+"&skuId="+blank
            for settled in (ITEM,ITEM+"&skuId=239"):
                scope,path=self.pending()
                scope.check(NEW_TAB,raw,observing=True)
                with self.assertRaisesRegex(Hold,"^no_document$"):
                    scope.check(NEW_TAB,settled,observing=True)
                self.assertEqual(scope.current,path[-1])
                self.assertEqual(scope.confirm(NEW_TAB,settled),(NEW,settled))
                self.assertFalse(edge.same_taobao_item(raw,settled))
                self.assertFalse(edge.same_taobao_item(settled,raw,allow_default_sku=True))
            for other in (raw+"&sku=2",raw+"&skuProperties=3",raw+"&seller=1",raw+"bad"):
                self.assertFalse(edge.same_taobao_item(other,ITEM,allow_default_sku=True))
        self.assertFalse(edge.same_taobao_item(ITEM+"&skuId=12",ITEM,allow_default_sku=True))

    def test_clockwise_tab_return_guard_and_origin_still_apply(self):
        scope,path=self.landed()
        for listing in (tabs(ORIGINAL,(ORIGINAL,PRIVATE,NEW)),tabs(NEW,(ORIGINAL,PRIVATE,NEW,EXTRA))):
            with self.assertRaisesRegex(Hold,"^edge_scope$"):
                scope.check(listing,ITEM+"&spm=abc",observing=True,refresh_path=path)
        for url,reason in (("https://login.taobao.com/","signin"),
                           ("https://sec.taobao.com/","verification"),
                           (ITEM+"&action=buy","unknown_origin")):
            with self.assertRaisesRegex(Hold,"^"+reason+"$"):
                scope.check(NEW_TAB,url,observing=True,refresh_path=path,allow_default_sku=True)
        scope.allow_return(path[-2],path)
        with self.assertRaisesRegex(Hold,"^edge_scope$"):
            scope.check(NEW_TAB,ITEM+"&spm=abc",observing=True,refresh_path=path)
        self.assertEqual(scope.current,path[-1])

    def test_only_unchanged_context_and_numeric_default_sku(self):
        full=ITEM+"&merchant=443&utparam=%7B%22test%22%3A1%7D&scm=123_test&spm=a.1"
        self.assertTrue(edge.same_taobao_item(full,full.replace("a.1","b.2")))
        self.assertTrue(edge.same_taobao_item(full,full+"&skuId=11",allow_default_sku=True))
        self.assertFalse(edge.same_taobao_item(full,full+"&skuId=11"))
        for other in (full.replace("item.taobao","detail.tmall"),full.replace("2345","7777"),
                      full.replace("443","444"),full+"#variant",full+"&skuId=",full+"&skuId=abc",
                      full+"&SKU_ID=123",full+"&skuId=23&SKUID=23",full+"&skuId=1&sku=1",
                      full+"&skuId=11&skuProperties=34",full+"&spm=z",full+"&utparam=444",
                      full+"&tradeAction=buy",full+"&target=https%3A%2F%2Fexample.com",
                      full+"&id=1234",full+"&skuId=%FF",full+"&id=",full+"&pvid=%0A"):
            with self.subTest(url=other):
                self.assertFalse(edge.same_taobao_item(full,other,allow_default_sku=True))

    def test_same_encoded_query_requires_the_same_scope_before_and_after_confirmation(self):
        scope=edge.Scope("Taobao",tabs(),HOME)
        scope.expect("results",TERM)
        origin=LIST+"&fixed_context=1&sourceId=tb.index"
        path=[scope.start,scope.confirm(NEW_TAB,origin)]
        listing="https://s.taobao.com/search?tab=all&q=联轴器+软轴&fixed_context=1&page=1&spm=tag"
        with self.assertRaisesRegex(Hold,"^no_document$"):
            scope.check(NEW_TAB,listing,observing=True,refresh_path=path)
        self.assertEqual(scope.current,path[-1])
        self.assertTrue(scope.owns_list(path))
        for other in (listing.replace("软轴","其他"),listing+"&Q=other",listing+"&page=2",
                      listing.replace("context=1","context=3"),listing+"&action=pay",listing+"&sort=low",
                      listing+"&callback=data",listing+"&tag=%GG",listing+"&track_id=%00",
                      listing+"&preLoadOrigin=https%3A%2F%2Fevil.invalid"):
            with self.subTest(url=other),self.assertRaises(Hold):
                scope.check(NEW_TAB,other,observing=True,refresh_path=path)
            self.assertEqual(scope.current,(NEW,listing))
            self.assertEqual(scope.confirmed_updates,1)

    def test_original_borrowed_document_is_never_rebound(self):
        scope=edge.Scope("Taobao",tabs(),LIST,resume_query=TERM)
        with self.assertRaisesRegex(Hold,"^edge_scope$"):
            scope.check(tabs(),LIST+"&page=1",observing=True,refresh_path=[scope.start])
        self.assertEqual(scope.current,scope.start)

    def test_same_search_with_preload_spelling_and_escaped_source_tag(self):
        tags="&clientPreloadId=preload_1234567890123&spm=a.b%2Fc_3.x"
        self.assertTrue(edge.same_taobao_results(LIST,LIST+tags,TERM))
        for value in ("https%3A%2F%2Fevil.invalid","%2F%2Fevil.invalid","x/../y","x//y",
                      "x%2Fy%2Fz","tag%3Faction%3Dbuy","a%5Cb"):
            self.assertFalse(edge.same_taobao_results(LIST,LIST+"&spm="+value,TERM))
        self.assertFalse(edge.same_taobao_results(LIST,LIST+tags+"&page=2",TERM))
        self.assertFalse(edge.same_taobao_results(LIST,LIST+tags.replace("preload_","other_"),TERM))
