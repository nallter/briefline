"""Independent retrieval contracts, including misses and cross-project isolation."""
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase

import retrieval as r


class RetrievalTests(TestCase):
    def test_no_knowledge_no_query_no_single_word(self):
        self.assertEqual([], r.retrieve({"title": "雨季创意市集"}, "strategy"))
        knowledge = "素材库｜市集开放日延至周末。\n参考｜拍摄入镜的许可条件。"
        self.assertEqual([], r.retrieve({"knowledge": knowledge}, "story"))
        self.assertEqual([], r.retrieve({"title": "市集礼物", "knowledge": knowledge}, "story"))
        self.assertEqual([], r.retrieve({"title": "99", "knowledge": "特价99元"}, "copy"))

    def test_chinese_feedback_and_role_context(self):
        b = dict(facts="盛夏市集的主题为陶器", knowledge=(
            "售卖场次｜市集周末开放。\n许可｜市集拍摄入镜前先征得同意。\n"
            "公告｜地下停车场维修，请绕行。"))
        self.assertEqual(["K2"], [h["id"] for h in r.retrieve(b, "story")])
        self.assertEqual([], r.retrieve(b, "strategy"))
        self.assertEqual("K3", r.retrieve(b, "strategy", "补充停车场维修情况")[0]["id"])

    def test_chunk_overlap_and_stable_ids(self):
        raw = "说明书｜" + "春" * 277 + "湖畔市集开放" + "秋" * 55 + "\n\n夏季陶艺课堂"
        b = {"title": "湖畔市集开放", "knowledge": raw}
        hits = r.retrieve(b, "copy")
        second = next(hit for hit in hits if hit["id"] == "K2")
        self.assertIn("湖畔市集开放", second["text"])
        self.assertEqual("说明书", second["title"])
        self.assertTrue(all(len(hit["text"]) <= 280 for hit in hits))
        later = r.retrieve(dict(b, title="夏季陶艺课堂"), "strategy")
        self.assertEqual(("K3", "资料第 3 行"), (later[0]["id"], later[0]["title"]))

    def test_top_three_and_duplicate_passages(self):
        raw = "\n".join(f"信息|印章图案为{name}" for name in ["银杏", "银杏", "蕨叶", "野花", "松枝"])
        b = {"goal": "介绍印章图案", "knowledge": raw}
        result = r.retrieve(b, "story")
        self.assertEqual(["K1", "K3", "K4"], [h["id"] for h in result])
        self.assertEqual(result, r.retrieve(b, "story"))
        for hit in result:
            self.assertEqual({"id", "title", "text", "score"}, set(hit))
            self.assertGreater(hit["score"], 0)

    def test_project_scope(self):
        def scoped(name):
            question = dict(brand="ＸＲ７００", knowledge=f"设备单|xr700 {name}")
            return r.retrieve(question, "design")[0]["text"]
        names = ["摄影棚", "艺术馆", "创意街", "剧场"] * 5
        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertEqual([f"xr700 {n}" for n in names], list(workers.map(scoped, names)))

    def test_citation_membership(self):
        hits = [{"id": "K1"}, {"id": "K3"}]
        self.assertEqual({"used": ["K3", "K1"], "invalid": ["K2", "K0"]},
                         r.citations("［Ｋ３］[K1] [K2、K3] [ k0 ] [K2] K5", hits))
        self.assertEqual({"used": [], "invalid": ["K1"]}, r.citations("[K1]", []))
        self.assertEqual({"used": [], "invalid": []}, r.citations("无引用", hits))

    def test_benchmark_has_hard_negatives(self):
        result = r.benchmark()
        self.assertEqual(result["cases"], len(result["rows"]))
        self.assertGreater(result["hits"], result["baseline"])
        self.assertGreaterEqual(result["top1"], 10)
        self.assertEqual(result["hits"], sum(1 <= x["rank"] <= 3 for x in result["rows"]))
        self.assertEqual(result["top1"], sum(x["actual"] == x["expected"] for x in result["rows"]))
        self.assertTrue(any(row["rank"] == 0 for row in result["rows"]))
