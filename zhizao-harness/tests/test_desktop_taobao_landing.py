"""Offline scope tests. Reuse the inert native mock, never the real desktop."""
from unittest import TestCase
from urllib.parse import quote

from test_desktop_edge_scope import EXTRA, NEW, ORIGINAL, PRIVATE, Hold, edge, tabs


HOME = "https://www.taobao.com/"
ITEM = "https://item.taobao.com/item.htm?id=1234"
TERM = "导轨 滑块"
INITIAL = "https://s.taobao.com/search?q=" + quote(TERM)
FINAL = "https://s.taobao.com/search?page=1&q=导轨+滑块&spm=pc_detail.123.top_search.manual&tab=all"
CHILD = tabs(NEW, (ORIGINAL, PRIVATE, NEW))


class TaobaoResultsLanding(TestCase):
    def test_homepage_default_preload_only(self):
        preload=(INITIAL+"&clientPreloadId=preload-1234567890000&commend=all&ie=utf8"
                 "&initiative_id=tbindexz_20261230&preLoadOrigin=https%3A%2F%2Fwww.taobao.com"
                 "&search_type=item&sourceId=test&ssid=&spm=abc")
        self.assertTrue(edge.same_taobao_results(preload,preload+"&page=1&tab=all",TERM))
        for other in (preload.replace("www.taobao.com","example.com"),
                      preload.replace("=item","=shop"),preload+"&sourceId=a",preload+"&price=100"):
            self.assertFalse(edge.same_taobao_results(other,FINAL,TERM))

    def pending(self, origin=ITEM, listing=CHILD, first=INITIAL):
        scope=edge.Scope("Taobao", tabs(), origin, allow_detail=True)
        scope.expect("results", TERM)
        scope.check(listing, first, observing=True)
        return scope

    def test_only_observation_may_refresh_the_first_unconfirmed_landing(self):
        for origin,listing,key in ((ITEM,CHILD,NEW),(HOME,tabs(),ORIGINAL)):
            with self.subTest(origin=origin):
                scope=self.pending(origin,listing)
                with self.assertRaisesRegex(Hold, "^edge_scope$"):
                    scope.confirm(listing, FINAL)
                with self.assertRaisesRegex(Hold, "^edge_scope$"):
                    scope.check(listing, FINAL)
                self.assertEqual(scope.landing,(key,INITIAL))
                for url in (INITIAL+"&page=1",FINAL):
                    with self.assertRaisesRegex(Hold, "^no_document$"):
                        scope.check(listing,url,observing=True)
                    self.assertEqual(scope.current,(ORIGINAL,origin))
                    self.assertEqual(scope.landing,(key,url))
                    self.assertEqual(scope.check(listing,url,observing=True),(key,url))
                with self.assertRaisesRegex(Hold, "^edge_scope$"):
                    scope.check(listing,INITIAL,observing=True)
                self.assertEqual(scope.confirm(listing,FINAL),(key,FINAL))
                self.assertEqual(scope.list_query,TERM)
                self.assertEqual(scope.children,{NEW:(ORIGINAL,origin)} if key==NEW else {})
                with self.assertRaisesRegex(Hold, "^edge_scope$"):
                    scope.check(listing,INITIAL,observing=True)

    def test_confirmation_is_final_even_if_refresh_budget_is_unused(self):
        scope=self.pending()
        scope.confirm(CHILD,INITIAL)
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            scope.check(CHILD,FINAL,observing=True)

    def test_other_destinations_queries_or_tabs_cannot_replace_a_landing(self):
        scope=self.pending()
        for url in (ITEM,HOME, INITIAL+"&page=2",INITIAL+"&tab=shop",INITIAL+"&sort=up",
                    INITIAL+"&q=",INITIAL+"&q=other",INITIAL+"&spm=https%3A%2F%2Finvalid",
                    INITIAL+"&tab=all&tab=all",INITIAL+"&spm=%FF",INITIAL+"#anchor",
                    INITIAL.replace("search?", "search/?"),INITIAL.replace("?q=", "?q=x"),
                    "https://other.invalid/search?q="+quote(TERM),INITIAL+"&action=pay"):
            with self.subTest(url=url), self.assertRaisesRegex(Hold,"^(edge_scope|unknown_origin)$"):
                scope.check(CHILD,url,observing=True)
        for listing in (tabs(),tabs(ORIGINAL,(ORIGINAL,PRIVATE,NEW)),
                        tabs(NEW,(ORIGINAL,PRIVATE,NEW,EXTRA)),tabs(EXTRA,(ORIGINAL,PRIVATE,EXTRA))):
            with self.subTest(listing=listing), self.assertRaisesRegex(Hold, "^edge_scope$"):
                scope.check(listing,FINAL,observing=True)
        for url,reason in (("https://login.taobao.com/","signin"),("https://sec.taobao.com/","verification")):
            with self.subTest(url=url), self.assertRaisesRegex(Hold,"^"+reason+"$"):
                scope.check(CHILD,url,observing=True)
        self.assertEqual(scope.landing,(NEW,INITIAL))
        self.assertEqual(scope.landing_updates,0)

    def test_nondefault_initial_parameters_are_not_silently_dropped(self):
        for suffix in ("&q=","&page=2","&tab=shop","&filter=wide"):
            scope=self.pending(first=INITIAL+suffix)
            with self.subTest(suffix=suffix),self.assertRaisesRegex(Hold, "^edge_scope$"):
                scope.check(CHILD,FINAL,observing=True)

    def test_changing_terms_on_the_owned_list_requires_the_new_query(self):
        scope=self.pending(HOME)
        path=[scope.start,scope.confirm(CHILD,INITIAL)]
        scope.expect_refresh(path,"螺丝")
        new="https://s.taobao.com/search?q=螺丝"
        scope.check(CHILD,new,observing=True)
        with self.assertRaisesRegex(Hold, "^edge_scope$"):
            scope.check(CHILD,FINAL,observing=True)
        with self.assertRaisesRegex(Hold, "^no_document$"):
            scope.check(CHILD,new+"&tab=all",observing=True)
        scope.confirm(CHILD,new+"&tab=all")
        self.assertEqual(scope.list_query,"螺丝")
