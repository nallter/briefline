"""Offline acceptance, malformed handoffs, and labeled evaluation checks."""
import unittest

import engine
import quality


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.brief = dict(title="湖边风景展", scene="活动宣传", brand="悠游",
                          audience="热爱摄影的读者", goal="邀请读者预约参展",
                          facts="周六上午在湖边展出摄影作品。", tone="自然松弛",
                          channels=list(engine.CHANNELS), duration=30, avoid="最便宜")

    def test_all_offline_scenarios(self):
        for scene in engine.SCENES:
            for tone in engine.TONES:
                for duration in (15, 30, 60):
                    brief = dict(self.brief, scene=scene, tone=tone, duration=duration)
                    art = {}
                    for agent in ("strategy", "copy", "story", "design", "review"):
                        art[agent] = engine.run(agent, brief, art)
                        with self.subTest(scene=scene, tone=tone, duration=duration, agent=agent):
                            self.assertEqual(quality.inspect(agent, brief, art[agent]), [])

    def test_offline_concise_and_flagged_review(self):
        art = {}
        for agent in ("strategy", "copy", "story", "design"):
            art[agent] = engine.run(agent, self.brief, art, "精简；无口播")
            self.assertEqual([], quality.inspect(agent, self.brief, art[agent]))
        art["copy"] += "\n最便宜的摄影展"
        review = engine.run("review", self.brief, art)
        self.assertEqual([], quality.inspect("review", self.brief, review))

    def test_headings_are_not_content(self):
        for agent in ("strategy","copy","design","story","review"):
            self.assertTrue(quality.inspect(agent, self.brief, ""))
        text = "## 视觉方向\n冷色调\n## 封面排版\n主标题置顶\n## 图像提示词\n[K1]\n## 附件\n补充说明"
        self.assertIn("图像提示词", quality.inspect("design", self.brief, text)[0])

    def test_continuity_ignores_dialogue_and_requires_silent_placeholder(self):
        text = ("| 时段 | 画面与动作 | 口播 | 屏幕文字 |\n|---|---|---|---|\n"
                "|0–10 秒|俯拍水面|0–30 秒之间，请注意水波。|—|\n"
                "|10–30 秒|近景拍摄花朵|—|—|")
        self.assertFalse(quality.inspect("story", self.brief, text))
        for variant in ("11–30", "10–9", "10–10", "9–30", "10–29", "10–31", "待定"):
            self.assertTrue(quality.inspect("story", self.brief, text.replace("10–30", variant)))
        self.assertTrue(quality.inspect("story", self.brief, text.replace("|—|—|", "||—|")))

    def test_benchmark_confusion_matrix(self):
        result = quality.benchmark()
        self.assertEqual(len(result["rows"]), result["cases"])
        self.assertEqual(result["cases"], sum(result[k] for k in ("tp","tn","fp","fn")))
        self.assertGreater(result["tp"], 0)
        self.assertGreater(result["tn"], 0)
        self.assertEqual(0, result["fp"] + result["fn"])


if __name__ == "__main__":
    unittest.main()
