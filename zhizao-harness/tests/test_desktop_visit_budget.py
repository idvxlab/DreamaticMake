"""Per-line call limits, with no browser, account or live reviewer."""
from dataclasses import replace
from unittest import TestCase

from test_desktop_selection import Script, TITLE, QUERY, Hold, row
from test_desktop_navigation import runner
from test_desktop_screen import fixture
from test_desktop_screen_actions import cards, step


class VisitBudget(TestCase):
    def test_screen_cannot_start_another_visit_with_only_detail_calls_left(self):
        for remaining in (3,4,5):
            with self.subTest(remaining=remaining):
                f=cards(["open"])
                f.runner.steps=f.runner.model_budget-remaining
                with self.assertRaisesRegex(Hold,"^review_limit$"):
                    step(f)
                self.assertFalse(f.actions or f.decisions or f.captures)
                self.assertEqual(f.stages,["end_comparison"])

    def test_configurable_exact_boundary_leaves_choice_confirmation_and_sheet(self):
        for survey,limit in ((True,6),(False,5)):
            with self.subTest(survey=survey):
                f=cards(["open"])
                f.task._desktop_survey=survey
                f.runner.model_budget=limit+7
                f.runner.steps=7
                self.assertEqual(step(f)[0],"open")
                self.assertEqual(f.actions,["open","detail"])
                self.assertTrue(f.runner.enough_for_visit())
                self.assertFalse(f.runner.enough_for_visit(list_calls=1))
                self.assertEqual(f.runner.model_budget,limit+7)
                self.assertEqual(f.runner.model_budget-f.runner.steps,limit-1)

    def test_no_wait_scroll_or_query_change_without_a_following_review(self):
        for mode in ("screen","titles"):
            for action in ("wait","scroll","refine"):
                with self.subTest(mode=mode,action=action):
                    f=cards([action]) if mode=="screen" else runner([action])
                    f.runner.queries=(QUERY,"导轨用轴承")
                    f.runner.tried=[QUERY]
                    f.view="results"
                    f.runner.model_budget=6
                    with self.assertRaisesRegex(Hold,"^review_limit$"):
                        f.runner.shortlist()
                    self.assertEqual(len(f.decisions),1)
                    self.assertFalse(f.actions or f.runner.refine_requested)
                    self.assertEqual(f.runner.navigation.previous,"start")
                    self.assertNotIn("wait_results",f.stages)
                    self.assertNotIn("change_search",f.stages)

    def test_only_scroll_surfaces_skip_the_final_useless_model_call(self):
        f=cards(["scroll"])
        f.raw=[replace(f.card,product="",browse_only=True)]
        f.runner.model_budget=6
        with self.assertRaisesRegex(Hold,"^review_limit$"):
            step(f)
        self.assertFalse(f.decisions or f.actions)

    def test_adjusted_limit_is_checked_again_before_opening(self):
        def reduce(f):
            f.runner.model_budget-=1
            return "open"
        for f in (cards([reduce]),runner([reduce]),Script()):
            with self.subTest(navigation=bool(f.runner.navigation),attached=f.runner.attached):
                f.view="results"
                f.runner.model_budget=6 if f.runner.navigation else 5
                if not f.runner.navigation:
                    def legacy(stage,data,picture):
                        reduce(f)
                        return dict(index=1),{}
                    f.runner.model=legacy
                with self.assertRaisesRegex(Hold,"^review_limit$"):
                    f.runner.shortlist()
                self.assertFalse(f.actions or f.runner.results_pin)
                self.assertNotIn("opening",f.stages)
                self.assertEqual(f.runner.steps,1)

    def test_redraw_cannot_spend_the_detail_reserve(self):
        def redraw(f):
            f.color="red"
            return "open"
        f=fixture([redraw,"open"])
        f.runner.model_budget=6
        with self.assertRaisesRegex(Hold,"^review_limit$"):
            f.runner.shortlist()
        self.assertEqual(len(f.decisions),1)
        self.assertEqual(f.runner.steps,1)
        self.assertNotIn("opening",f.stages)
        self.assertFalse(f.actions)

    def test_no_search_with_insufficient_budget_or_scroll_on_legacy_rejection(self):
        for f,minimum in ((runner([]),6),(Script(),5)):
            f.runner.model_budget=minimum-1
            with self.assertRaisesRegex(Hold,"^review_limit$"):
                f.runner.run()
            self.assertFalse(f.actions or f.calls)
        f=Script()
        f.view="results"
        f.runner.model_budget=5
        f.runner.model=lambda *args:(dict(index=0),{})
        with self.assertRaisesRegex(Hold,"^review_limit$"):
            f.runner.shortlist()
        self.assertFalse(f.actions)
        self.assertEqual(f.runner.steps,1)

    def test_warning_takes_precedence_over_budget_and_finish_stays_deliberate(self):
        def warn(f):
            f.raw.append(row("账号存在异常"))
            return "scroll"
        f=cards([warn])
        f.runner.model_budget=6
        with self.assertRaisesRegex(Hold,"^account_abnormal$"):
            step(f)
        self.assertFalse(f.actions)
        f=runner(["finish"],queries=(QUERY,"轴承套件"))
        f.runner.model_budget=6
        with self.assertRaisesRegex(Hold,"^no_match$"):
            f.runner.run()
        self.assertEqual(f.stages.count("end_comparison"),1)

    def test_two_observations_survive_both_low_budget_exit_paths(self):
        # Each detail in this synthetic store needs one title, one choice,
        # one detail decision and one empty table survey. The third listing
        # must never be opened, even if the final list decision is a wait.
        for limit in (13,14):
            with self.subTest(limit=limit):
                f=runner(["open","open","wait"],details=["review","review"])
                f.runner.model_budget=limit
                back=f.return_results
                def another(pin,view):
                    ok=back(pin,view)
                    count=f.actions.count("open")
                    f.url=f"https://item.jd.com/{580+count}.html"
                    name=TITLE+" 组合"+str(count)
                    f.card=replace(f.card,name=name,product=f.url)
                    f.header=replace(f.header,name=name)
                    return ok
                f.return_results=another
                result=f.runner.run()
                self.assertEqual(result["stage"],"assessed")
                self.assertEqual(result["decision"]["status"],"hold")
                self.assertEqual(len({r["url"] for r in result["reviewed"]}),2)
                self.assertEqual(f.actions.count("submit"),1)
                self.assertEqual(f.actions.count("open"),2)
                self.assertEqual(f.actions.count("back"),1 if limit==13 else 2)
                self.assertEqual(f.runner.steps,limit-5)
                self.assertEqual(f.stages.count("end_comparison"),1)
                self.assertNotIn("wait_results",f.stages)
