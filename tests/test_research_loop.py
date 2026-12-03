"""Tests for the multi-round research loop, run directly against the runner."""

import asyncio

import pytest

from app.agent.llm import CoverageAssessment
from app.agent.runner import ResearchRunner
from app.schemas import JobStatus, Source
from tests.conftest import FakeLLM, FakeSearch


def run_job(store, search, llm, max_rounds: int = 3):
    runner = ResearchRunner(
        store=store,
        search=search,
        llm=llm,
        max_search_queries=4,
        max_results_per_query=5,
        max_research_rounds=max_rounds,
    )
    job = store.create("What changed in the latest release?")
    return asyncio.run(runner.run(job.id))


def test_stops_after_one_round_when_sources_are_sufficient(store, fake_search, fake_llm):
    job = run_job(store, fake_search, fake_llm)

    assert job.status == JobStatus.COMPLETED
    assert job.rounds == 1
    assert fake_search.calls == ["query one", "query two"]
    assert len(fake_llm.assess_calls) == 1


def test_follow_up_queries_trigger_another_round(store, fake_search):
    fake_search.results["query three"] = [
        Source(title="D", url="https://d.example", snippet="delta"),
    ]
    llm = FakeLLM(
        assessments=[CoverageAssessment(sufficient=False, follow_up_queries=["query three"])]
    )

    job = run_job(store, fake_search, llm)

    assert job.status == JobStatus.COMPLETED
    assert job.rounds == 2
    assert job.search_queries == ["query one", "query two", "query three"]
    assert "https://d.example" in [s.url for s in job.sources]


def test_loop_is_capped_at_three_rounds(store):
    search = FakeSearch(
        results={
            "query one": [Source(title="A", url="https://a.example")],
            "query three": [Source(title="C", url="https://c.example")],
            "query four": [Source(title="D", url="https://d.example")],
            "query five": [Source(title="E", url="https://e.example")],
        }
    )
    llm = FakeLLM(
        queries=["query one"],
        assessments=[
            CoverageAssessment(sufficient=False, follow_up_queries=["query three"]),
            CoverageAssessment(sufficient=False, follow_up_queries=["query four"]),
            CoverageAssessment(sufficient=False, follow_up_queries=["query five"]),
        ],
    )

    job = run_job(store, search, llm, max_rounds=3)

    assert job.status == JobStatus.COMPLETED
    assert job.rounds == 3
    # Round 3 is the last allowed round, so no coverage check follows it.
    assert len(llm.assess_calls) == 2
    assert search.calls == ["query one", "query three", "query four"]
    assert "query five" not in search.calls


def test_single_round_cap_never_assesses_coverage(store, fake_search):
    llm = FakeLLM(
        assessments=[CoverageAssessment(sufficient=False, follow_up_queries=["query three"])]
    )

    job = run_job(store, fake_search, llm, max_rounds=1)

    assert job.rounds == 1
    assert llm.assess_calls == []


def test_loop_stops_when_model_proposes_no_follow_ups(store, fake_search):
    llm = FakeLLM(assessments=[CoverageAssessment(sufficient=False, follow_up_queries=[])])

    job = run_job(store, fake_search, llm)

    assert job.rounds == 1
    assert job.status == JobStatus.COMPLETED


def test_sources_are_deduplicated_across_rounds(store):
    search = FakeSearch(
        results={
            "query one": [Source(title="A", url="https://a.example")],
            "query three": [
                Source(title="A again", url="https://a.example"),
                Source(title="B", url="https://b.example"),
            ],
        }
    )
    llm = FakeLLM(
        queries=["query one"],
        assessments=[CoverageAssessment(sufficient=False, follow_up_queries=["query three"])],
    )

    job = run_job(store, search, llm)

    assert [s.url for s in job.sources] == ["https://a.example", "https://b.example"]


def test_job_fails_when_no_round_finds_sources(store):
    llm = FakeLLM(
        assessments=[
            CoverageAssessment(sufficient=True, follow_up_queries=["q3"]),
            CoverageAssessment(sufficient=True, follow_up_queries=["q4"]),
        ]
    )
    search = FakeSearch(results={})

    job = run_job(store, search, llm)

    # An empty result set is not "sufficient", so the loop keeps going to the cap.
    assert job.status == JobStatus.FAILED
    assert job.error == "No sources were found for this question"
    assert job.rounds == 3
    assert job.search_queries == ["query one", "query two", "q3", "q4"]


def test_zero_round_cap_is_rejected(store, fake_search, fake_llm):
    with pytest.raises(ValueError, match="at least 1"):
        ResearchRunner(
            store=store,
            search=fake_search,
            llm=fake_llm,
            max_search_queries=4,
            max_results_per_query=5,
            max_research_rounds=0,
        )
