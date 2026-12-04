"""Tests for report verification against sources, with a capped number of revisions."""

import asyncio

import pytest

from app.agent.llm import LLMError, ResearchLLM, VerificationResult
from app.agent.runner import ResearchRunner
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch


class FailingVerifierLLM(FakeLLM):
    async def verify_report(self, question, sources, report):
        raise LLMError("verifier unavailable")


def run_job(store, llm, max_revisions: int = 2, verify_reports: bool = True):
    search = FakeSearch(results={"query one": [Source(title="A", url="https://a.example", snippet="s")]})
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=1,
        max_report_revisions=max_revisions,
        verify_reports=verify_reports,
    )
    job = store.create("Is the report checked?")
    return asyncio.run(runner.run(job.id))


def test_verification_off_skips_checker_and_revisions(store):
    llm = FakeLLM(
        queries=["query one"],
        verifications=[VerificationResult(agrees=False, issues=["claim X not in sources"])],
    )

    job = run_job(store, llm, verify_reports=False)

    assert job.status == JobStatus.COMPLETED
    assert job.report == "Report [1]."
    assert job.verified is None
    assert job.verification_issues == []
    assert llm.verify_calls == 0
    assert llm.revision_calls == [[]]  # only the initial write


def test_agreeing_report_is_verified_without_revisions(store):
    llm = FakeLLM(queries=["query one"])

    job = run_job(store, llm)

    assert job.status == JobStatus.COMPLETED
    assert job.verified is True
    assert job.verification_issues == []
    assert llm.verify_calls == 1
    assert llm.revision_calls == [[]]  # only the initial write, no revision notes


def test_unsupported_claim_triggers_one_revision(store):
    llm = FakeLLM(
        queries=["query one"],
        verifications=[
            VerificationResult(agrees=False, issues=["claim X not in sources"]),
            VerificationResult(agrees=True),
        ],
    )

    job = run_job(store, llm)

    assert job.verified is True
    assert job.verification_issues == []
    assert llm.revision_calls == [[], ["claim X not in sources"]]


def test_revision_cap_stops_the_loop_and_reports_remaining_issues(store):
    always_wrong = [VerificationResult(agrees=False, issues=[f"problem {i}"]) for i in range(5)]
    llm = FakeLLM(queries=["query one"], verifications=always_wrong)

    job = run_job(store, llm, max_revisions=2)

    assert job.status == JobStatus.COMPLETED
    assert job.verified is False
    assert job.verification_issues == ["problem 2"]
    assert llm.verify_calls == 3  # initial check plus two after revisions
    assert len(llm.revision_calls) == 3  # initial write plus two revisions


def test_zero_revision_cap_checks_once_and_does_not_rewrite(store):
    llm = FakeLLM(
        queries=["query one"],
        verifications=[VerificationResult(agrees=False, issues=["bad"])],
    )

    job = run_job(store, llm, max_revisions=0)

    assert job.verified is False
    assert job.verification_issues == ["bad"]
    assert llm.verify_calls == 1
    assert llm.revision_calls == [[]]


def test_verifier_failure_keeps_the_report_unchecked(store):
    llm = FailingVerifierLLM(queries=["query one"], report="Report text.")

    job = run_job(store, llm)

    assert job.status == JobStatus.COMPLETED
    assert job.report == "Report text."
    assert job.verified is None
    assert job.verification_issues == []


def test_negative_revision_cap_is_rejected(store, fake_search, fake_llm):
    with pytest.raises(ValueError, match="cannot be negative"):
        ResearchRunner(
            store=store,
            search=fake_search,
            llm=fake_llm,
            max_search_queries=4,
            max_results_per_query=5,
            max_research_rounds=1,
            max_report_revisions=-1,
        )


class JsonBackend:
    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def complete(self, system, prompt, max_tokens):
        return self.reply


def test_verifier_parses_agree_and_issues_from_model_output():
    llm = ResearchLLM(planner=JsonBackend("[]"), writer=JsonBackend(
        '{"agrees": true, "issues": ["one unsupported claim"]}'
    ))

    result = asyncio.run(llm.verify_report("q", [], "report"))

    # An issue list overrides a stated agreement.
    assert result.agrees is False
    assert result.issues == ["one unsupported claim"]


def test_verifier_accepts_clean_agreement():
    llm = ResearchLLM(planner=JsonBackend("[]"), writer=JsonBackend('{"agrees": true, "issues": []}'))

    result = asyncio.run(llm.verify_report("q", [], "report"))

    assert result == VerificationResult(agrees=True, issues=[])
