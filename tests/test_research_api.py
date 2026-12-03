"""End-to-end API tests for the research endpoints, using fake providers."""

from app.schemas import JobStatus


def test_health_check(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_job_runs_to_completion(client, fake_llm):
    response = client.post("/api/research", json={"query": "What is retrieval augmented generation?"})

    assert response.status_code == 202
    created = response.json()
    assert created["query"] == "What is retrieval augmented generation?"

    # TestClient runs background tasks before returning, so the job is finished.
    job = client.get(f"/api/research/{created['id']}").json()
    assert job["status"] == JobStatus.COMPLETED.value
    assert job["search_queries"] == ["query one", "query two"]
    assert job["report"] == "Report [1]."
    assert job["error"] is None


def test_sources_are_deduplicated_by_url(client):
    created = client.post("/api/research", json={"query": "dedupe these sources"}).json()

    job = client.get(f"/api/research/{created['id']}").json()
    urls = [source["url"] for source in job["sources"]]
    assert urls == ["https://a.example", "https://b.example", "https://c.example"]


def test_report_is_written_from_collected_sources(client, fake_llm):
    client.post("/api/research", json={"query": "use the sources"})

    assert [source.url for source in fake_llm.written_with] == [
        "https://a.example",
        "https://b.example",
        "https://c.example",
    ]


def test_get_unknown_job_returns_404(client):
    response = client.get("/api/research/does-not-exist")

    assert response.status_code == 404
    assert response.json()["detail"] == "Research job not found"


def test_list_jobs_returns_summaries(client):
    client.post("/api/research", json={"query": "first question"})
    client.post("/api/research", json={"query": "second question"})

    response = client.get("/api/research")

    assert response.status_code == 200
    jobs = response.json()
    assert len(jobs) == 2
    assert {job["query"] for job in jobs} == {"first question", "second question"}
    assert all(job["status"] == "completed" for job in jobs)
    assert "report" not in jobs[0]


def test_query_too_short_is_rejected(client):
    response = client.post("/api/research", json={"query": "hi"})

    assert response.status_code == 422


def test_failed_search_marks_job_failed(store, client, fake_search):
    fake_search.fail = True

    created = client.post("/api/research", json={"query": "search will break"}).json()

    job = client.get(f"/api/research/{created['id']}").json()
    assert job["status"] == JobStatus.FAILED.value
    assert job["error"] == "No sources were found for this question"
    assert job["report"] is None
