"""Tests for the claim map: parsing claim output, and the runner storing claims on jobs."""

import asyncio
import json

from app.agent.llm import LLMError, ResearchLLM
from app.agent.runner import ResearchRunner
from app.schemas import Claim, JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch


class ReplyBackend:
    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def complete(self, system: str, prompt: str, max_tokens: int) -> str:
        return self.reply


SOURCES = [Source(title="A", url="https://a.example", snippet="alpha"), Source(title="B", url="https://b.example", snippet="beta")]


def extract(reply: str) -> list[Claim]:
    llm = ResearchLLM(planner=ReplyBackend(reply), writer=ReplyBackend("writer should not run"))
    return asyncio.run(llm.extract_claims("question", SOURCES, "Report [1]."))


def test_claim_map_runs_on_the_planner_not_the_writer():
    class CountingBackend(ReplyBackend):
        def __init__(self, reply: str) -> None:
            super().__init__(reply)
            self.calls = 0

        async def complete(self, system: str, prompt: str, max_tokens: int) -> str:
            self.calls += 1
            return self.reply

    planner = CountingBackend('[{"claim": "Alpha.", "confidence": 0.7, "sources": [1]}]')
    writer = CountingBackend("writer should not run")
    llm = ResearchLLM(planner=planner, writer=writer)

    claims = asyncio.run(llm.extract_claims("question", SOURCES, "Report [1]."))

    assert [c.text for c in claims] == ["Alpha."]
    assert planner.calls == 1
    assert writer.calls == 0


def test_parses_claims_with_confidence_and_sources():
    reply = json.dumps(
        [{"claim": "Alpha is true.", "confidence": 0.9, "sources": [1]}]
    )

    claims = extract(reply)

    assert claims == [Claim(text="Alpha is true.", confidence=0.9, sources=[1])]


def test_clamps_confidence_and_drops_unknown_source_numbers():
    reply = json.dumps(
        [{"claim": "Beta.", "confidence": 1.7, "sources": [2, 2, 9, 0, "1", True]}]
    )

    claims = extract(reply)

    assert claims[0].confidence == 1.0
    assert claims[0].sources == [2]


def test_skips_malformed_items_and_keeps_the_rest():
    reply = json.dumps(
        [
            {"claim": "", "confidence": 0.5, "sources": [1]},
            {"claim": "No score.", "sources": [1]},
            {"claim": "Bool score.", "confidence": True, "sources": [1]},
            "not an object",
            {"claim": "Good one.", "confidence": 0.4, "sources": []},
        ]
    )

    claims = extract(reply)

    assert [c.text for c in claims] == ["Good one."]


def test_keeps_valid_claims_around_a_malformed_one():
    reply = (
        '[{"claim": "Good A.", "confidence": 0.9, "sources": [1]}, '
        '{"claim": "Bad "quote" here.", "confidence": 0.5, "sources": [2]}, '
        '{"claim": "Good B.", "confidence": 0.3, "sources": []}]'
    )

    assert [c.text for c in extract(reply)] == ["Good A.", "Good B."]


def test_accepts_array_wrapped_in_code_fence():
    reply = '```json\n[{"claim": "Gamma.", "confidence": 0.6, "sources": [1]}]\n```'

    assert extract(reply)[0].text == "Gamma."


def test_rejects_output_without_an_array():
    try:
        extract("no claims here")
    except LLMError:
        return
    raise AssertionError("expected LLMError")


class ClaimsFailLLM(FakeLLM):
    async def extract_claims(self, question, sources, report):
        self.claim_calls += 1
        raise LLMError("claim model unavailable")


def run_job(store, llm, build_claim_map: bool):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="s")]})
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=1,
        build_claim_map=build_claim_map,
    )
    job = store.create("Build a claim map?")
    return asyncio.run(runner.run(job.id))


def test_claim_map_is_stored_on_the_job_when_enabled(store):
    claims = [Claim(text="Report says A.", confidence=0.8, sources=[1])]
    llm = FakeLLM(queries=["query one"], claims=claims)

    job = run_job(store, llm, build_claim_map=True)

    assert job.status == JobStatus.COMPLETED
    assert job.claims == claims
    assert llm.claim_calls == 1


def test_claim_map_is_skipped_when_disabled(store):
    llm = FakeLLM(queries=["query one"], claims=[Claim(text="x", confidence=0.5)])

    job = run_job(store, llm, build_claim_map=False)

    assert job.claims == []
    assert llm.claim_calls == 0


def test_claim_map_failure_keeps_the_report(store):
    llm = ClaimsFailLLM(queries=["query one"])

    job = run_job(store, llm, build_claim_map=True)

    assert job.status == JobStatus.COMPLETED
    assert job.report == "Report [1]."
    assert job.claims == []
