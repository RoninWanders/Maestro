"""Regression test for DirectorOrchestrator.plan when total_duration_sec is None."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from services.director import orchestrator as orch_mod
from services.director.schema import ProductionPlan


class _FakePlanner:
    def __init__(self, llm_generate=None, llm_generate_streaming=None):
        self.llm_generate = llm_generate
        self.llm_generate_streaming = llm_generate_streaming

    def plan(self, **kwargs) -> ProductionPlan:
        return ProductionPlan(
            skill_type="music_video",
            shots=[],
            total_duration_sec=None,
        )


class OrchestratorTotalDurationNoneTests(unittest.TestCase):
    def test_plan_handles_none_total_duration_sec(self) -> None:
        flags = orch_mod.DirectorFlags()
        flags.use_prompt_validation = False
        orchestrator = orch_mod.DirectorOrchestrator(flags=flags)

        with patch.dict(orch_mod._PLANNER_MAP, {"music_video": _FakePlanner}):
            plan = orchestrator.plan("music_video")

        self.assertEqual(plan.total_duration_sec, 0.0)
        self.assertEqual(plan.shots, [])


if __name__ == "__main__":
    unittest.main()
