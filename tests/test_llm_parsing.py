"""Unit tests for parsing model output in the LLM wrapper."""

import pytest

from app.agent.llm import LLMError, _extract_json


def parse_array(text: str):
    return _extract_json(text, "[", "]", list, "Planner")


def parse_object(text: str):
    return _extract_json(text, "{", "}", dict, "Coverage check")


def test_parses_plain_json_array():
    assert parse_array('["a", "b"]') == ["a", "b"]


def test_parses_array_wrapped_in_prose_or_code_fence():
    text = 'Here are the queries:\n```json\n["x", "y"]\n```'

    assert parse_array(text) == ["x", "y"]


def test_rejects_array_output_without_brackets():
    with pytest.raises(LLMError, match="did not contain JSON list"):
        parse_array("no list here")


def test_rejects_invalid_array_json():
    with pytest.raises(LLMError, match="not valid JSON"):
        parse_array("[not, json]")


def test_rejects_object_where_array_was_expected():
    with pytest.raises(LLMError, match="not a JSON list"):
        parse_array('{"queries": ["a"]}')


def test_parses_plain_json_object():
    value = parse_object('{"sufficient": true, "follow_up_queries": []}')

    assert value == {"sufficient": True, "follow_up_queries": []}


def test_parses_object_wrapped_in_code_fence():
    text = 'Assessment:\n```json\n{"sufficient": false, "follow_up_queries": ["q"]}\n```'

    assert parse_object(text)["follow_up_queries"] == ["q"]


def test_rejects_array_where_object_was_expected():
    with pytest.raises(LLMError, match="not a JSON dict"):
        parse_object('["a", "b"]')
