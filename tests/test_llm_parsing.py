"""Unit tests for parsing planner output in the LLM wrapper."""

import pytest

from app.agent.llm import LLMError, _parse_json_array


def test_parses_plain_json_array():
    assert _parse_json_array('["a", "b"]') == ["a", "b"]


def test_parses_array_wrapped_in_prose_or_code_fence():
    text = 'Here are the queries:\n```json\n["x", "y"]\n```'

    assert _parse_json_array(text) == ["x", "y"]


def test_rejects_output_without_array():
    with pytest.raises(LLMError, match="did not contain a JSON array"):
        _parse_json_array("no list here")


def test_rejects_invalid_json():
    with pytest.raises(LLMError, match="not valid JSON"):
        _parse_json_array("[not, json]")


def test_rejects_json_that_is_not_an_array():
    with pytest.raises(LLMError, match="not a JSON array"):
        _parse_json_array('{"queries": ["a"]}')
