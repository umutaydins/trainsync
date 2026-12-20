import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

from trainsync.core.settings import Settings
from trainsync.entrypoints.api.app import create_app
from trainsync.modules.apple_health.import_schemas import (
    ImportListOut,
    ImportOpenedOut,
    ImportOpenIn,
    ImportOut,
    ImportRefusalOut,
    ImportTokenOut,
    UploadStateOut,
    fault_text,
)
from trainsync.modules.apple_health.models import ImportFault
from trainsync.modules.apple_health.schemas import (
    PROBLEM_TEXTS,
    AppleHealthOut,
    HealthIngestIn,
    HealthTokenOut,
    IngestOut,
    ProblemCode,
)
from trainsync.modules.body.schemas import DailyTotalsOut
from trainsync.modules.hevy.schemas import HevyWebhookIn
from trainsync.modules.nutrition.schemas import TdeeOut
from trainsync.modules.proposals.llm.schemas import DraftIn, DraftOut, ExplanationOut
from trainsync.modules.proposals.schemas import ProposalPage

REPO_ROOT = Path(__file__).resolve().parents[4]
TAGS = {
    "auth",
    "webhooks",
    "activities",
    "stats",
    "sync",
    "health",
    "training",
    "nutrition",
    "proposals",
    "chats",
    "me",
    "admin",
}
# Reachable without signing in.
PUBLIC_V1 = {
    "GET /v1/auth/registration",
    "POST /v1/auth/register",
    "POST /v1/auth/login",
    "POST /v1/auth/reset",
}
# The one route with a credential of its own, which no session and no API key opens (ADR 0049).
INGEST = "POST /v1/health/ingest"
INGEST_SCHEME = "HealthIngestToken"
# The upload of an import, with the import's own token alone (P9.3, ADR 0011's update).
UPLOADS = {
    "GET /v1/health/imports/{import_id}",
    "PUT /v1/health/imports/{import_id}/pieces/{offset}",
}
UPLOAD_SCHEME = "HealthImportToken"


@pytest.fixture
def spec(settings: Settings) -> dict[str, Any]:
    return create_app(settings).openapi()


def _operations(spec: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [
        (f"{method.upper()} {path}", op)
        for path, ops in spec["paths"].items()
        for method, op in ops.items()
    ]


def _has_example(content: dict[str, Any], schemas: dict[str, Any]) -> bool:
    for media in content.values():
        if "example" in media or "examples" in media:
            return True
        ref = media.get("schema", {}).get("$ref", "")
        if ref and "examples" in schemas[ref.rsplit("/", 1)[-1]]:
            return True
    return False


def test_every_operation_has_summary_tag_and_examples(spec: dict[str, Any]) -> None:
    schemas = spec["components"]["schemas"]
    problems = []
    for name, op in _operations(spec):
        if not op.get("summary"):
            problems.append(f"{name}: no summary")
        if not set(op.get("tags", [])) & TAGS:
            problems.append(f"{name}: no known tag")
        body = op.get("requestBody", {}).get("content")
        if body and not _has_example(body, schemas):
            problems.append(f"{name}: request body without example")
        for code, response in op["responses"].items():
            if "content" in response and not _has_example(response["content"], schemas):
                problems.append(f"{name}: {code} response without example")
    assert problems == []


# Models whose examples must hold every required field (P9.13 QA finding 1, P9.14). FastAPI
# leaves the nulls of an example out of the document, so an example with a null in a required
# field shows a body the route would refuse, or an answer it never gives. The walk follows `$ref`,
# not a union told apart by a field: each member of `Reason` is named here (P9.5).
EXAMPLES_KEEP_REQUIRED = (
    "AppleHealthOut",
    "ApproveIn",
    "DailyTotalsOut",
    "DeloadEndReason",
    "DeloadReason",
    "DraftIn",
    "DraftOut",
    "EnergyTargetReason",
    "ExplanationOut",
    "GoalVolumeCutReason",
    "HealthTokenOut",
    "HevyConnectionOut",
    "HevyExerciseLinkIn",
    "HevyExerciseLinkOut",
    "HevyExerciseLinkPage",
    "HevyPushIn",
    "HevySyncOut",
    "HevyWebhookAck",
    "HevyWebhookSecretOut",
    "ImportListOut",  # P9.3
    "ImportOpenIn",
    "ImportOpenedOut",
    "ImportOut",
    "ImportRefusalOut",
    "ImportTokenOut",
    "IngestOut",
    "LeftOutChange",
    "LlmDraftReason",
    "LowAdherenceReason",
    "OverperformanceReason",
    "ProgramDiffOut",
    "ProgramOut",
    "ProgramVersionPage",
    "ProposalOut",
    "ProposalPage",
    "ProteinTargetReason",
    "RejectIn",
    "RevertIn",
    "StalledLiftReason",
    "TdeeOut",
    "TemplateSwitchReason",
    "UploadStateOut",
    "VolumeRebalanceReason",
    "WorkoutSummary",
)


def _ref(schema: dict[str, Any]) -> str | None:
    """The component a property points at, also through `anyOf` with null."""
    refs = [s["$ref"] for s in [schema, *schema.get("anyOf", [])] if "$ref" in s]
    return refs[0].rsplit("/", 1)[-1] if refs else None


def _missing(
    example: object, name: str, schemas: dict[str, Any], path: str, seen: set[str]
) -> list[str]:
    """The required fields the example lacks, in it and in the objects it nests."""
    seen.add(name)
    schema = schemas[name]
    if not isinstance(example, dict):
        return []
    missing = [f"{path}.{field}" for field in schema.get("required", []) if field not in example]
    for field, value in example.items():
        prop = schema.get("properties", {}).get(field, {})
        if (target := _ref(prop)) is not None:
            missing += _missing(value, target, schemas, f"{path}.{field}", seen)
        elif prop.get("type") == "array" and (target := _ref(prop.get("items", {}))):
            for i, item in enumerate(value):
                missing += _missing(item, target, schemas, f"{path}.{field}[{i}]", seen)
    return missing


def test_examples_keep_their_required_fields(spec: dict[str, Any]) -> None:
    schemas = spec["components"]["schemas"]
    seen: set[str] = set()
    missing = []
    for name in EXAMPLES_KEEP_REQUIRED:
        examples = schemas[name].get("examples", [])
        assert examples, name
        for i, example in enumerate(examples):
            missing += _missing(example, name, schemas, f"{name}[{i}]", seen)
    assert missing == []
    # The nested models were checked through the examples that hold them.
    assert {"HevyImportOut", "HevyBudgetOut", "CircuitOut", "HevyLinkCounts"} <= seen
    assert {"ProgramDayOut", "PlannedExerciseOut", "ProgramVersionOut", "ExerciseOut"} <= seen
    assert {"ProposedChangeOut", "AdherenceWeek", "TdeeWindowOut"} <= seen
    assert {"DailyTotalOut", "IngestProblem"} <= seen
    assert {"ImportCounts"} <= seen


def test_every_kind_of_reason_is_in_the_list_above(spec: dict[str, Any]) -> None:
    """P9.5: a new member of the union `ProposalOut.reasons` holds joins the list. Eight rules of
    the program review, two of nutrition (P9.6), one of a draft (P9.7)."""
    reasons = spec["components"]["schemas"]["ProposalOut"]["properties"]["reasons"]["items"]
    names = {member["$ref"].rsplit("/", 1)[-1] for member in reasons["oneOf"]}
    assert len(names) == 11
    assert names <= set(EXAMPLES_KEEP_REQUIRED)


def test_the_proposal_examples_are_answers_the_api_gives(spec: dict[str, Any]) -> None:
    """Read back through the models with what they leave out as null, so a change or a reason of
    another form fails here: the walk above does not look into the unions."""
    for example in spec["components"]["schemas"]["ProposalPage"]["examples"]:
        page = ProposalPage.model_validate(example)
        assert page.model_dump(mode="json", exclude_none=True) == example


def test_the_draft_examples_are_answers_the_api_gives(spec: dict[str, Any]) -> None:
    """P9.7: read back like the proposals above; the proposal in it holds a union too."""
    for name, model in (("DraftOut", DraftOut), ("ExplanationOut", ExplanationOut)):
        [example] = spec["components"]["schemas"][name]["examples"]
        answer = model.model_validate(example)
        assert answer.model_dump(mode="json", exclude_none=True) == example
    [wish] = spec["components"]["schemas"]["DraftIn"]["examples"]
    assert DraftIn.model_validate(wish).model_dump() == wish


def test_the_tdee_examples_are_answers_the_api_gives(spec: dict[str, Any]) -> None:
    """P9.6: read back through the models; and the estimate follows from its windows, the oldest
    first, each window's number from its intake and its change of weight (ADR 0046)."""
    examples = spec["components"]["schemas"]["TdeeOut"]["examples"]
    for example in examples:
        answer = TdeeOut.model_validate(example)
        assert answer.model_dump(mode="json", exclude_none=True) == example
    estimated = examples[0]
    so_far = None
    for w in reversed(estimated["windows"]):
        number = w["mean_intake_kcal"] - w["weight_change_kg_per_week"] * 1100
        assert number == pytest.approx(w["tdee_kcal"])
        so_far = number if so_far is None else (2 * so_far + number) / 3
    assert so_far == pytest.approx(estimated["tdee_kcal"], abs=0.05)


def test_the_hevy_webhook_body_examples_are_bodies_the_route_takes(spec: dict[str, Any]) -> None:
    """P9.15: the request body of `POST /webhooks/hevy` is documented inline (the route reads the
    body itself), so the walk above does not reach it; the route validates with this model."""
    body = spec["paths"]["/webhooks/hevy"]["post"]["requestBody"]["content"]["application/json"]
    examples = [body["example"], *body["schema"]["examples"]]
    assert len(examples) == 2
    for example in examples:
        HevyWebhookIn.model_validate(example)


def test_the_health_ingest_s_request_example_is_a_body_of_its_form(spec: dict[str, Any]) -> None:
    """P9.2: documented inline like the webhook's, so the walk above does not reach it. Each line
    has the four parts a line needs; what a line may hold is read by the parser's tests."""
    body = spec["paths"]["/v1/health/ingest"]["post"]["requestBody"]["content"]["application/json"]
    examples = [body["example"], *body["schema"]["examples"]]
    assert len(examples) == 2
    for example in examples:
        samples = HealthIngestIn.model_validate(example).samples
        assert isinstance(samples, str)
        assert [len(line.split("|")) for line in samples.splitlines()] == [5, 5, 4]


def test_the_apple_health_examples_are_answers_the_api_gives(spec: dict[str, Any]) -> None:
    """P9.2: read back through the models; the counts of the ingest's add up: every line that is
    not blank is in one of the five, every line that could be used is in `by_kind`, and every one
    left out has its problem, named with its own text."""
    schemas = spec["components"]["schemas"]
    for model in (AppleHealthOut, DailyTotalsOut, HealthTokenOut, IngestOut):
        [example] = schemas[model.__name__]["examples"]
        answer = model.model_validate(example)
        assert answer.model_dump(mode="json", by_alias=True) == example
    [example] = schemas["IngestOut"]["examples"]
    ingest = IngestOut.model_validate(example)
    used = ingest.inserted + ingest.updated + ingest.duplicate
    assert (used, sum(ingest.by_kind.values())) == (18, 18)
    assert ingest.ignored + ingest.refused == sum(p.lines for p in ingest.problems) == 3
    assert set(PROBLEM_TEXTS) == set(ProblemCode)
    assert [p.text for p in ingest.problems] == [PROBLEM_TEXTS[p.code] for p in ingest.problems]


IMPORT_MODELS = (
    ImportListOut,
    ImportOpenIn,
    ImportOpenedOut,
    ImportOut,
    ImportRefusalOut,
    ImportTokenOut,
    UploadStateOut,
)


def test_the_import_examples_are_answers_the_api_gives(
    spec: dict[str, Any], settings: Settings
) -> None:
    """P9.3: read back through the models with what they leave out as null; a failed one's text is
    its code's, and the counts of a total's days add up."""
    schemas = spec["components"]["schemas"]
    for model in IMPORT_MODELS:
        examples = schemas[model.__name__]["examples"]
        for example in examples:
            answer = model.model_validate(example)
            assert answer.model_dump(mode="json", exclude_none=True) == example
    for example in schemas["ImportOut"]["examples"]:
        answer = ImportOut.model_validate(example)
        assert (answer.state == "failed") == (answer.error is not None)
        if answer.error is not None:
            assert answer.error_text == fault_text(ImportFault(answer.error), settings)
        for totals in answer.counts.totals.values():
            assert totals.inserted + totals.updated <= totals.days


def test_every_refusal_of_an_import_is_a_body_the_api_gives(spec: dict[str, Any]) -> None:
    """P9.3: the examples of each refusal under the routes of an import, read back through the
    model; each is named by its code."""
    found = set()
    for name, op in _operations(spec):
        if "/apple-health/imports" not in name and "/health/imports" not in name:
            continue
        for code, response in op["responses"].items():
            media = response.get("content", {}).get("application/json", {})
            if media.get("schema", {}).get("$ref", "").endswith("/ImportRefusalOut"):
                for label, example in media["examples"].items():
                    refusal = ImportRefusalOut.model_validate(example["value"])
                    assert refusal.model_dump(mode="json", exclude_none=True) == example["value"]
                    assert label == refusal.code.value, (name, code)
                    found.add((name, code, label))
    imports, one = "/v1/me/apple-health/imports", "/v1/me/apple-health/imports/{import_id}"
    upload, piece = (
        "/v1/health/imports/{import_id}",
        "/v1/health/imports/{import_id}/pieces/{offset}",
    )
    assert found == {
        (f"POST {imports}", "409", "import_open"),
        (f"POST {imports}", "413", "too_large"),
        (f"POST {imports}", "429", "too_many_imports"),
        (f"POST {imports}", "503", "no_room"),
        (f"DELETE {one}", "409", "import_ended"),
        (f"POST {one}/token", "409", "not_uploading"),
        (f"GET {upload}", "401", "credential_refused"),
        (f"PUT {piece}", "401", "credential_refused"),
        (f"PUT {piece}", "409", "wrong_offset"),
        (f"PUT {piece}", "411", "length_required"),
        (f"PUT {piece}", "413", "too_large"),
        (f"PUT {piece}", "503", "no_room"),
        (f"PUT {piece}", "503", "not_stored"),
    }


def test_every_endpoint_is_documented(spec: dict[str, Any]) -> None:
    assert {name for name, _ in _operations(spec)} == {
        "GET /health/live",
        "GET /health/ready",
        "GET /auth/strava/login",
        "GET /auth/strava/callback",
        "GET /webhooks/strava",
        "POST /webhooks/strava",
        "POST /webhooks/hevy",
        "GET /v1/auth/registration",
        "POST /v1/auth/register",
        "POST /v1/auth/login",
        "POST /v1/auth/logout",
        "POST /v1/auth/reset",
        "GET /v1/me",
        "PATCH /v1/me",
        "POST /v1/me/password",
        "GET /v1/me/sessions",
        "DELETE /v1/me/sessions/{session_id}",
        "POST /v1/admin/invites",
        "GET /v1/admin/invites",
        "DELETE /v1/admin/invites/{invite_id}",
        "GET /v1/admin/users",
        "POST /v1/admin/users/{user_id}/reset-link",
        "GET /v1/activities",
        "GET /v1/activities/{strava_activity_id}",
        "GET /v1/stats/weekly",
        "GET /v1/stats/summary",
        "GET /v1/stats/series",
        "GET /v1/stats/heatmap",
        "GET /v1/stats/prs",
        "GET /v1/sync/status",
        "GET /v1/me/settings",
        "GET /v1/me/coach-preview",
        "PATCH /v1/me/settings",
        "GET /v1/me/export",
        "DELETE /v1/me",
        "GET /v1/me/strava",
        "POST /v1/me/strava/authorize-url",
        "DELETE /v1/me/strava",
        "GET /v1/me/hevy",
        "PUT /v1/me/hevy",
        "PATCH /v1/me/hevy",  # P9.17: the routine push switch
        "DELETE /v1/me/hevy",
        "GET /v1/me/hevy/exercises",
        "PUT /v1/me/hevy/exercises/{template_id}",
        "POST /v1/me/hevy/webhook-secret",
        "DELETE /v1/me/hevy/webhook-secret",
        "GET /v1/me/apple-health",  # P9.2
        "POST /v1/me/apple-health/token",
        "DELETE /v1/me/apple-health/token",
        "POST /v1/health/ingest",
        "POST /v1/me/apple-health/imports",  # P9.3
        "GET /v1/me/apple-health/imports",
        "GET /v1/me/apple-health/imports/{import_id}",
        "DELETE /v1/me/apple-health/imports/{import_id}",
        "POST /v1/me/apple-health/imports/{import_id}/token",
        "GET /v1/health/imports/{import_id}",
        "PUT /v1/health/imports/{import_id}/pieces/{offset}",
        "GET /v1/me/telegram",
        "POST /v1/me/telegram/code",
        "DELETE /v1/me/telegram",
        "GET /v1/telegram/chats/{chat_id}",
        "POST /v1/telegram/chats/{chat_id}/link",
        "DELETE /v1/telegram/chats/{chat_id}",
        "GET /v1/checkins",
        "GET /v1/checkins/summary",
        "GET /v1/checkins/{day}",
        "PUT /v1/checkins/{day}",
        "GET /v1/training/body-metrics",
        "PUT /v1/training/body-metrics/{day}",
        "PUT /v1/body/measurements",
        "GET /v1/body/measurements",
        "DELETE /v1/body/measurements/{measurement_id}",
        "GET /v1/body/trend",
        "GET /v1/body/daily-totals",  # P9.2
        "POST /v1/goals",
        "GET /v1/goals",
        "GET /v1/goals/{goal_id}",
        "PATCH /v1/goals/{goal_id}",
        "DELETE /v1/goals/{goal_id}",
        "GET /v1/goals/{goal_id}/progress",
        "GET /v1/proposals",
        "GET /v1/proposals/{proposal_id}",
        "POST /v1/proposals/{proposal_id}/approve",
        "POST /v1/proposals/{proposal_id}/reject",
        "POST /v1/proposals/draft",  # P9.7
        "POST /v1/proposals/{proposal_id}/explanation",
        "GET /v1/training/exercises",
        "POST /v1/training/exercises",
        "PATCH /v1/training/exercises/{exercise_id}",
        "GET /v1/training/exercises/{exercise_id}/progress",
        "GET /v1/training/programs",
        "POST /v1/training/programs",
        "GET /v1/training/programs/active",
        "GET /v1/training/programs/active/next-day",
        "DELETE /v1/training/programs/{program_id}",
        "GET /v1/training/programs/{program_id}",
        "PUT /v1/training/programs/{program_id}",
        "POST /v1/training/programs/{program_id}/activate",
        "GET /v1/training/programs/{program_id}/versions",
        "GET /v1/training/programs/{program_id}/diff",
        "POST /v1/training/programs/{program_id}/revert",
        "GET /v1/training/plates",
        "POST /v1/training/programs/generate",
        "GET /v1/training/prs",
        "GET /v1/training/volume/weekly",
        "GET /v1/training/workouts",
        "PUT /v1/training/workouts/{client_id}",
        "DELETE /v1/training/workouts/{workout_id}",
        "GET /v1/training/workouts/{workout_id}",
        "POST /v1/training/workouts/{workout_id}/finish",
        "DELETE /v1/training/workouts/{workout_id}/sets/{client_id}",
        "PUT /v1/training/workouts/{workout_id}/sets/{client_id}",
        "GET /v1/nutrition/foods",
        "POST /v1/nutrition/foods",
        "GET /v1/nutrition/foods/lookup",
        "PATCH /v1/nutrition/foods/{food_id}",
        "PUT /v1/nutrition/foods/{food_id}/favorite",
        "DELETE /v1/nutrition/foods/{food_id}/favorite",
        "GET /v1/nutrition/log",
        "PUT /v1/nutrition/log/{client_id}",
        "DELETE /v1/nutrition/log/{client_id}",
        "GET /v1/nutrition/profile",
        "PUT /v1/nutrition/profile",
        "GET /v1/nutrition/summary",
        "GET /v1/nutrition/summary/weekly",
        "GET /v1/nutrition/tdee",
    }


def _schemes(op: dict[str, Any]) -> set[str]:
    return {scheme for requirement in op.get("security", []) for scheme in requirement}


def test_v1_routes_declare_their_auth_and_401(spec: dict[str, Any]) -> None:
    """A session token or an API key (ADR 0034); the sign-in routes themselves are public, and the
    health ingest has a token of its own and takes nothing else (ADR 0049), as do the two routes of
    an import's upload (P9.3)."""
    for name, op in _operations(spec):
        if " /v1/" not in name or name in PUBLIC_V1:
            continue
        if name == INGEST:
            assert op["security"] == [{INGEST_SCHEME: []}]
        elif name in UPLOADS:
            assert op["security"] == [{UPLOAD_SCHEME: []}], name
        else:
            schemes = _schemes(op)
            assert {"HTTPBearer", "APIKeyHeader"} <= schemes or schemes == {"APIKeyHeader"}, name
        assert "401" in op["responses"], name


def test_the_health_token_s_scheme_is_the_ingest_s_alone(spec: dict[str, Any]) -> None:
    declared = spec["components"]["securitySchemes"][INGEST_SCHEME]
    assert {"type": "http", "scheme": "bearer"}.items() <= declared.items()
    assert [name for name, op in _operations(spec) if INGEST_SCHEME in _schemes(op)] == [INGEST]


def test_the_import_token_s_scheme_is_the_upload_s_alone(spec: dict[str, Any]) -> None:
    declared = spec["components"]["securitySchemes"][UPLOAD_SCHEME]
    assert {"type": "http", "scheme": "bearer"}.items() <= declared.items()
    assert {name for name, op in _operations(spec) if UPLOAD_SCHEME in _schemes(op)} == UPLOADS


def _export_script() -> ModuleType:
    path = REPO_ROOT / "scripts" / "export_openapi.py"
    module_spec = importlib.util.spec_from_file_location("export_openapi", path)
    assert module_spec is not None
    assert module_spec.loader is not None
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def test_docs_openapi_json_is_current() -> None:
    script = _export_script()
    committed = (REPO_ROOT / "docs" / "openapi.json").read_text(encoding="utf-8")
    assert committed == script.render(), "run: uv run python scripts/export_openapi.py"


async def test_docs_page_is_served(settings: Settings) -> None:
    app = create_app(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        docs = await client.get("/docs")
        spec = await client.get("/openapi.json")
    assert docs.status_code == 200
    assert "swagger" in docs.text.lower()
    assert spec.json()["paths"].keys() >= {"/v1/activities", "/webhooks/strava"}
