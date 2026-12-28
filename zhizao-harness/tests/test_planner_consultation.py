import unittest

from zhizao.planner import instruction_files


class ConsultationPrompts(unittest.TestCase):
    full = ("prompts/system.md", "AGENTS.md", "prompts/recipe.md")

    def test_explicit_measurement_only(self):
        for request in ("纸上只记着 28。先别建模，告诉我该量什么。",
                        "板厚 5.5 毫米。这一步先告诉我下一项怎么量，暂时别出文件。",
                        "这次不要出图，只想知道从哪里量到哪里。"):
            with self.subTest(request=request):
                self.assertEqual(self.full[:2], instruction_files(request, {"research": {"records": []}}))

    def test_repairs_edits_and_unrestricted_questions_keep_recipe_syntax(self):
        for request in ("怎么量完就能设计支架？", "只告诉我怎么量。", "先别建模。",
                        "给底座和外壳分别建模，告诉我安装孔距怎么量。",
                        "先别建模，告诉我轴怎么量，并把孔向右移 2 mm。",
                        "先别建模，告诉我怎么量，然后帮我出图。",
                        "先别建模，告诉我怎么量，同时帮我把孔径改成 6 mm。",
                        "暂时别出文件，请把 6 mm 记入库存，再说怎么量。"):
            with self.subTest(request=request):
                self.assertEqual(self.full, instruction_files(request, {}))
        for context in ({"geometry_error": "碰撞"}, {"rejected_recipe": "{}"}):
            self.assertEqual(self.full, instruction_files("先别建模，告诉我该量什么。", context))
