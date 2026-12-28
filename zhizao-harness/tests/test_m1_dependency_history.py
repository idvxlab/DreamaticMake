"""Rechecks must reach driven hardware without fanning out across a base."""
import unittest

from zhizao import m1_integration as sync


def baseline():
    layout=dict(slots=[
        dict(part="motor",mount="bed"),
        dict(part="coupler",mount="motor",included_with="motor"),
        dict(part="controller",mount="bed"),
        dict(part="sensor",mount="bed")])
    design=dict(mates=[dict(a="coupler",b="shaft"),dict(a="lever",b="stop")],
                motion=dict(joints=[dict(kind="rotate",law="sine",parts=["shaft","lever"])]))
    return dict(project="bench",design=design,integration=dict(layout=layout,
                slots=[dict(part="motor",reference={"version":"prior"})]))


class DependencyHistory(unittest.TestCase):
    def test_withdrawal_follows_included_output_and_joint_before_and_after_redesign(self):
        work=dict(project="bench",revision=1)
        sync.inherit(work,baseline(),None)
        recheck=sync.recheck(work)["motor"]
        self.assertIsNone(recheck["after"])
        self.assertEqual(recheck["parts"],["bed","coupler","lever","motor","shaft","stop"])
        work["draft"]=dict(mates=[dict(a="motor",b="flange")],motion={})
        self.assertEqual(sync.recheck(work)["motor"]["parts"],sorted([*recheck["parts"],"flange"]))

    def test_control_joint_association_and_ambiguous_inference(self):
        for outputs,expected in [([dict(kind="servo",part="motor",joint=0)],True),
                                 ([dict(kind="servo",part="motor")],True),
                                 ([dict(kind="servo",part="motor"),dict(kind="servo",part="other")],False)]:
            with self.subTest(outputs=outputs):
                active=baseline()
                active["design"]["mates"]=[]
                active["design"]["systems"]=dict(control=dict(outputs=outputs))
                work=dict(revision=1)
                sync.inherit(work,active,None)
                self.assertEqual("lever" in sync.recheck(work)["motor"]["parts"],expected)

    def test_mounted_siblings_not_a_driven_chain(self):
        active=baseline()
        active["integration"]["slots"][0]["part"]="controller"
        work=dict(revision=1)
        sync.inherit(work,active,None)
        self.assertEqual(sync.recheck(work)["controller"]["parts"],["bed","controller"])


if __name__=="__main__":
    unittest.main()
