"""Changing screw length or mate order must not count as deleting a check."""
from copy import deepcopy
import unittest

from zhizao.m1_completion import protect_repair


def baseline():
    return dict(rules=[],parts=[dict(id=pid,code="box") for pid in ("top","base","end")],
                mates=[dict(kind="hole_pattern",a="top",b=pid,axis="z",count=4) for pid in ("base","end")],
                systems=dict(fasteners=[dict(mate=0,kind="bolt_nut",head="top",length_mm=12,nut_tool="5 mm")]))


class FastenerRepair(unittest.TestCase):
    def test_renumber_or_correct_length(self):
        old=baseline()
        new=deepcopy(old)
        new["mates"].reverse()
        new["systems"]["fasteners"][0].update(mate=1,length_mm=14,note="从顶端穿入")
        protect_repair(old,new)

    def test_no_removal_substitution_or_reduced_coverage(self):
        for problem in ("delete","other","head","other_pair","fewer_holes","drop_tool","drop_length"):
            with self.subTest(problem=problem):
                before=baseline()
                after=deepcopy(before)
                rows=after["systems"]["fasteners"]
                if problem=="delete":
                    rows.clear()
                elif problem=="other":
                    rows[0]={"kind":"other","mate":0,"note":"装饰"}
                elif problem=="head":
                    rows[0]["head"]="base"
                elif problem=="other_pair":
                    rows[0]["mate"]=1
                elif problem=="fewer_holes":
                    after["mates"][0]["count"]=2
                else:
                    rows[0].pop("nut_tool" if problem=="drop_tool" else "length_mm")
                with self.assertRaisesRegex(ValueError,"紧固"):
                    protect_repair(before,after)

    def test_distinct_hole_groups_cannot_share_one_declaration(self):
        old=baseline()
        old["mates"][1]["b"]="base"
        old["systems"]["fasteners"].append(dict(old["systems"]["fasteners"][0],mate=1))
        after=deepcopy(old)
        after["systems"]["fasteners"].pop()
        with self.assertRaisesRegex(ValueError,"紧固"):
            protect_repair(old,after)


if __name__=="__main__":
    unittest.main()
