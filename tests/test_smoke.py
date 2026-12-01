"""作用：验证标准库冒烟脚本接受预算内恢复成功的任务。"""

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


class SmokeTests(unittest.TestCase):
    def test_recovered_second_attempt_is_valid(self):
        """功能：允许第二次执行成功。输入：self。输出：None，断言冒烟不误报失败。"""
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        sys.path.insert(0, str(scripts))
        try:
            spec = importlib.util.spec_from_file_location("smoke", scripts / "smoke.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        finally:
            sys.path.pop(0)
        for graph_version in ("p1-text-v1", "p2-after-sales-v1"):
            with self.subTest(graph_version=graph_version):
                steps = ["classify", "lookup_order", "recommend", "reply"]
                if graph_version == "p2-after-sales-v1":
                    steps.append("policy_rules")
                responses = [
                    {"mode": "mock"}, {"status": "ready"}, {"ticket_id": "ticket", "run_id": "run"},
                    {"status": "succeeded", "attempts": 2, "graph_version": graph_version, "result": {
                        "mode": "mock", "intent": "logistics", "steps": steps,
                    }}, {"status": "resolved"},
                ]
                with patch.object(sys, "argv", ["smoke"]), patch.object(
                    module, "read_config", return_value={"DEMO_API_TOKEN": "synthetic"}
                ), patch.object(module, "request", side_effect=responses):
                    module.main()


if __name__ == "__main__":
    unittest.main()
