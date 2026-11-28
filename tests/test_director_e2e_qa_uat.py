"""Comprehensive Regression, Integration, E2E, QA, and UAT tests for Maestro Director."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from routes.director_pipeline import create_director_pipeline_router
from services.director import orchestrator as orch_mod
from services.director.schema import ProductionPlan, ShotPlan


def _make_shot(shot_id: int, duration_sec: float = 6.0) -> ShotPlan:
    return ShotPlan.from_dict(
        {
            "shot_id": f"shot_{shot_id}",
            "index": shot_id,
            "duration_sec": duration_sec,
            "skill_type": "music_video",
            "scene_goal": f"Traveler with brass lantern in rain-washed courtyard, shot {shot_id}.",
            "visual_prompt": f"Traveler with brass lantern in rain-washed courtyard, shot {shot_id}.",
        }
    )


class _DeterministicMusicVideoPlanner:
    def __init__(self, llm_generate=None, llm_generate_streaming=None):
        self.llm_generate = llm_generate
        self.llm_generate_streaming = llm_generate_streaming

    def plan(self, **kwargs) -> ProductionPlan:
        return ProductionPlan(
            skill_type="music_video",
            title=kwargs.get("title", "Barish Ke Baad"),
            global_style="Hand-painted Studio Ghibli watercolor",
            shots=[_make_shot(1, 6.5), _make_shot(2, 8.0)],
            total_duration_sec=None,  # Intentionally omitted to test schema invariant
        )


class DirectorRegressionTests(unittest.TestCase):
    """Regression: total_duration_sec=None must never crash formatters or orchestrator."""

    def test_schema_computes_total_duration_when_none(self) -> None:
        empty_plan = ProductionPlan(skill_type="music_video", shots=[], total_duration_sec=None)
        self.assertEqual(empty_plan.total_duration_sec, 0.0)

        shot_plan = ProductionPlan(
            skill_type="music_video",
            shots=[_make_shot(1, 5.25), _make_shot(2, 4.75)],
            total_duration_sec=None,
        )
        self.assertEqual(shot_plan.total_duration_sec, 10.0)

    def test_from_dict_normalizes_missing_total_duration(self) -> None:
        rehydrated = ProductionPlan.from_dict(
            {
                "skill_type": "music_video",
                "shots": [
                    {"shot_id": "shot_1", "index": 1, "duration_sec": 7.5, "visual_prompt": "Rain."},
                ],
            }
        )
        self.assertEqual(rehydrated.total_duration_sec, 7.5)


class DirectorIntegrationTests(unittest.TestCase):
    """Integration: extracted /api/v1/director/pipeline router via FastAPI TestClient."""

    def _build_client(self, state: dict) -> TestClient:
        app = FastAPI()
        router = create_director_pipeline_router(
            init_pipeline=lambda: state.setdefault("inited", True),
            start_pipeline_payload=lambda body: state["start_fn"](body),
            require_director_pipeline=lambda pid: None,
            get_save_path=lambda: "/tmp/maestro_test_outputs",
        )
        app.include_router(router)
        return TestClient(app)

    def test_router_strips_private_fields_and_handles_lifecycle(self) -> None:
        async def _fake_start(body: dict) -> dict:
            return {"pipeline_id": "pipe-123"}

        state = {"start_fn": _fake_start}
        client = self._build_client(state)

        start_resp = client.post("/api/v1/director/pipeline/start", json={"pipeline_type": "music_video"})
        self.assertEqual(start_resp.status_code, 200)
        self.assertEqual(start_resp.json(), {"pipeline_id": "pipe-123"})

        fake_status = {
            "pipeline_id": "pipe-123",
            "status": "running",
            "phase": "planning",
            "params": {"secret": "internal"},
            "_agent_access_owner_id": "owner-1",
            "out_dir": "/tmp/internal",
        }
        with patch("services.director_pipeline.get_pipeline_status", return_value=fake_status):
            status_resp = client.get("/api/v1/director/pipeline/pipe-123")
        self.assertEqual(status_resp.status_code, 200)
        body = status_resp.json()
        self.assertEqual(body["status"], "running")
        self.assertNotIn("params", body)
        self.assertNotIn("_agent_access_owner_id", body)
        self.assertNotIn("out_dir", body)

        with patch("services.director_pipeline.get_pipeline_status", return_value=None):
            missing_resp = client.get("/api/v1/director/pipeline/missing")
        self.assertEqual(missing_resp.status_code, 404)

        with patch("services.director_pipeline.continue_pipeline", return_value=True):
            cont_resp = client.post("/api/v1/director/pipeline/pipe-123/continue", json={})
        self.assertEqual(cont_resp.status_code, 200)
        self.assertEqual(cont_resp.json(), {"status": "resumed"})

        with patch("services.director_pipeline.stop_pipeline", return_value=True), patch(
            "services.director_pipeline.get_pipeline", return_value={"_state_persisted": True}
        ):
            stop_resp = client.post("/api/v1/director/pipeline/pipe-123/stop")
        self.assertEqual(stop_resp.status_code, 200)
        self.assertTrue(stop_resp.json()["cancelled"])

        with patch("services.director_pipeline.resume_pipeline", return_value=(True, "ok")):
            res_resp = client.post("/api/v1/director/pipeline/pipe-123/resume")
        self.assertEqual(res_resp.status_code, 200)
        self.assertEqual(res_resp.json()["pipeline_id"], "pipe-123")


class DirectorE2ETests(unittest.TestCase):
    """E2E: Orchestrator plan -> validate -> render_plan."""

    def test_orchestrator_end_to_end_plan_and_render(self) -> None:
        flags = orch_mod.DirectorFlags()
        flags.use_prompt_validation = True
        orchestrator = orch_mod.DirectorOrchestrator(flags=flags)

        with patch.dict(orch_mod._PLANNER_MAP, {"music_video": _DeterministicMusicVideoPlanner}):
            plan = orchestrator.plan("music_video", title="Barish Ke Baad")
            rendered = orchestrator.render_plan(plan)

        self.assertEqual(plan.total_duration_sec, 14.5)
        self.assertEqual(len(rendered), 2)
        self.assertTrue(
            all(isinstance(r, dict) and (r.get("video_prompt") or r.get("t2v_prompt") or r.get("prompt")) for r in rendered)
        )


class DirectorQATests(unittest.TestCase):
    """QA: Boundary conditions and serialization round-trip fidelity."""

    def test_round_trip_preserves_explicit_total_duration_and_clamps_negative_shots(self) -> None:
        plan = ProductionPlan(
            skill_type="music_video",
            shots=[_make_shot(1, -3.0), _make_shot(2, 4.0)],
            total_duration_sec=None,
        )
        self.assertEqual(plan.total_duration_sec, 4.0)

        explicit = ProductionPlan(
            skill_type="music_video",
            shots=[_make_shot(1, 4.0)],
            total_duration_sec=12.0,
        )
        data = explicit.to_dict()
        restored = ProductionPlan.from_dict(data)
        self.assertEqual(restored.total_duration_sec, 12.0)


class DirectorUATTests(unittest.TestCase):
    """UAT: Macro Passions creator submits a bilingual track and polls status cleanly."""

    def test_creator_music_video_submission_and_status_acceptance(self) -> None:
        flags = orch_mod.DirectorFlags()
        flags.use_prompt_validation = False
        orchestrator = orch_mod.DirectorOrchestrator(flags=flags)

        with patch.dict(orch_mod._PLANNER_MAP, {"music_video": _DeterministicMusicVideoPlanner}):
            plan = orchestrator.plan("music_video", title="Barish Ke Baad [V2]")

        async def _accept_start(body: dict) -> dict:
            self.assertEqual(body["pipeline_type"], "music_video")
            self.assertIn("Barish ke baad", body["lyrics"])
            return {"pipeline_id": "mp-track01"}

        app = FastAPI()
        app.include_router(
            create_director_pipeline_router(
                init_pipeline=lambda: None,
                start_pipeline_payload=_accept_start,
                require_director_pipeline=lambda pid: None,
                get_save_path=lambda: "/tmp/maestro_uat",
            )
        )
        client = TestClient(app)

        start = client.post(
            "/api/v1/director/pipeline/start",
            json={
                "pipeline_type": "music_video",
                "lyrics": "Barish ke baad jab khule aasmaan",
                "video_model": "ltx2_22B_distilled_1_1",
            },
        )
        self.assertEqual(start.status_code, 200)
        pid = start.json()["pipeline_id"]

        with patch(
            "services.director_pipeline.get_pipeline_status",
            return_value={
                "pipeline_id": pid,
                "status": "completed",
                "phase": "done",
                "plan": plan.to_dict(),
                "output_files": ["track01_maestro.mp4"],
            },
        ):
            poll = client.get(f"/api/v1/director/pipeline/{pid}")
        self.assertEqual(poll.status_code, 200)
        self.assertEqual(poll.json()["status"], "completed")
        self.assertEqual(poll.json()["plan"]["total_duration_sec"], 14.5)


if __name__ == "__main__":
    unittest.main()
