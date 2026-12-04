"""Tests for per-user API keys: job ownership, 401 for unknown keys, open mode, legacy API_KEY."""

from types import SimpleNamespace

import pytest

import app.auth as auth
from app.config import parse_api_keys

ALICE = {"X-API-Key": "alice-key"}
BOB = {"X-API-Key": "bob-key"}


@pytest.fixture
def two_users(monkeypatch):
    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: SimpleNamespace(api_key="", api_keys="alice:alice-key,bob:bob-key"),
    )


def create_job(client, headers, query="What is the question?"):
    response = client.post("/api/research", json={"query": query}, headers=headers)
    assert response.status_code == 202
    return response.json()["id"]


def test_users_cannot_see_each_others_jobs_in_list(client, store, two_users):
    alice_job = create_job(client, ALICE, "alice question")
    bob_job = create_job(client, BOB, "bob question")

    alice_ids = {job["id"] for job in client.get("/api/research", headers=ALICE).json()}
    bob_ids = {job["id"] for job in client.get("/api/research", headers=BOB).json()}

    assert alice_ids == {alice_job}
    assert bob_ids == {bob_job}


def test_get_returns_404_for_another_users_job(client, store, two_users):
    alice_job = create_job(client, ALICE)

    assert client.get(f"/api/research/{alice_job}", headers=ALICE).status_code == 200
    other = client.get(f"/api/research/{alice_job}", headers=BOB)
    unknown = client.get("/api/research/no-such-job", headers=BOB)

    assert other.status_code == 404
    assert other.json() == unknown.json()


def test_briefing_returns_404_for_another_users_job(client, store, two_users):
    alice_job = create_job(client, ALICE)

    response = client.get(f"/api/research/{alice_job}/briefing.wav", headers=BOB)

    assert response.status_code == 404


def test_owner_is_recorded_and_not_exposed_in_responses(client, store, two_users):
    job_id = create_job(client, ALICE)

    assert store.get(job_id).owner == "alice"
    assert "owner" not in client.get(f"/api/research/{job_id}", headers=ALICE).json()


def test_unknown_key_is_rejected(client, two_users):
    assert client.get("/api/research", headers={"X-API-Key": "nobody"}).status_code == 401
    assert client.get("/api/research").status_code == 401
    assert client.post("/api/research", json={"query": "abc"}, headers={"X-API-Key": "nobody"}).status_code == 401


def test_no_keys_configured_means_open_and_unfiltered(client, store, monkeypatch):
    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(api_key="", api_keys=""))

    job_id = create_job(client, {})

    assert store.get(job_id).owner is None
    assert [job["id"] for job in client.get("/api/research").json()] == [job_id]
    assert client.get(f"/api/research/{job_id}").status_code == 200


def test_legacy_api_key_still_works_and_maps_to_default(client, store, monkeypatch):
    monkeypatch.setattr(auth, "get_settings", lambda: SimpleNamespace(api_key="s3cret-key", api_keys=""))

    job_id = create_job(client, {"X-API-Key": "s3cret-key"})

    assert store.get(job_id).owner == "default"
    assert client.get("/api/research", headers={"X-API-Key": "wrong"}).status_code == 401


def test_legacy_api_key_and_named_keys_work_together(client, store, monkeypatch):
    monkeypatch.setattr(
        auth,
        "get_settings",
        lambda: SimpleNamespace(api_key="legacy-key", api_keys="alice:alice-key"),
    )

    alice_job = create_job(client, ALICE)
    legacy_job = create_job(client, {"X-API-Key": "legacy-key"})

    assert store.get(alice_job).owner == "alice"
    assert store.get(legacy_job).owner == "default"
    assert [job["id"] for job in client.get("/api/research", headers=ALICE).json()] == [alice_job]


def test_parse_api_keys_reads_pairs_and_legacy_key():
    assert parse_api_keys("alice:k1, bob:k2", "legacy") == {"alice": "k1", "bob": "k2", "default": "legacy"}
    assert parse_api_keys("", "") == {}


def test_parse_api_keys_keeps_the_named_user_when_the_legacy_value_is_reused():
    assert parse_api_keys("alice:shared", "shared") == {"alice": "shared"}


@pytest.mark.parametrize("raw", ["alice", "alice:", ":key", "a:1,a:2"])
def test_parse_api_keys_rejects_malformed_entries(raw):
    with pytest.raises(ValueError):
        parse_api_keys(raw)


def test_parse_api_keys_rejects_default_name_clash_with_legacy_key():
    with pytest.raises(ValueError):
        parse_api_keys("default:other", "legacy")
