#!/usr/bin/env python3
"""Unit tests for image detection and parameter sanitization."""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from model_router_proxy import (
    request_contains_image,
    _contains_image_in_value,
    sanitize_request_params,
    parse_effort_map,
)


# ---------------------------------------------------------------------------
# Image detection
# ---------------------------------------------------------------------------

def test_anthropic_image_block():
    """Anthropic-style image content block."""
    body = {
        "model": "glm-5.1",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "What is in this image?"},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": "iVBORw0KGgoAAAANSUhEUg==",
                        },
                    },
                ],
            }
        ],
    }
    assert request_contains_image(body) is True


def test_openai_image_url_block():
    """OpenAI-style image_url content block."""
    body = {
        "model": "glm-5.1",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Describe this"},
                    {"type": "image_url", "image_url": {"url": "https://example.com/photo.jpg"}},
                ],
            }
        ],
    }
    assert request_contains_image(body) is True


def test_data_uri_in_string():
    """Data URI with image media type in a string field."""
    body = {
        "model": "glm-5.1",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "data:image/png;base64,iVBORw0KGgo="},
                ],
            }
        ],
    }
    assert request_contains_image(body) is True


def test_text_only():
    """Plain text-only request should not trigger image detection."""
    body = {
        "model": "glm-5.1",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Hello, how are you?"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "I am doing well, thanks!"}]},
            {"role": "user", "content": "What is 2+2?"},
        ],
    }
    assert request_contains_image(body) is False


def test_empty_messages():
    body = {"model": "glm-5.1", "messages": []}
    assert request_contains_image(body) is False


def test_string_content():
    """Message with string content (not array)."""
    body = {
        "model": "glm-5.1",
        "messages": [{"role": "user", "content": "Just a simple text message"}],
    }
    assert request_contains_image(body) is False


def test_tool_result_no_image():
    """Tool result content block should not trigger false positive."""
    body = {
        "model": "glm-5.1",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Read the file"}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_123", "name": "Read", "input": {"file_path": "/some/file.py"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_123", "content": "file contents here..."}]},
        ],
    }
    assert request_contains_image(body) is False


def test_tool_result_with_image():
    """Tool result that contains an image (e.g. Read tool reading an image file)."""
    body = {
        "model": "glm-5.1",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Look at this screenshot"}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_456", "name": "Read", "input": {"file_path": "/screenshot.png"}}]},
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_456",
                        "content": [
                            {
                                "type": "image",
                                "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="},
                            }
                        ],
                    },
                ],
            },
        ],
    }
    assert request_contains_image(body) is True


def test_deeply_nested_no_image():
    body = {
        "model": "glm-5.1",
        "messages": [{"role": "user", "content": [{"type": "text", "text": "Hello"}]}],
    }
    assert request_contains_image(body) is False


def test_json_types_no_image():
    assert _contains_image_in_value(42) is False
    assert _contains_image_in_value(3.14) is False
    assert _contains_image_in_value(True) is False
    assert _contains_image_in_value(None) is False
    assert _contains_image_in_value("hello world") is False
    assert _contains_image_in_value([]) is False
    assert _contains_image_in_value({}) is False


# ---------------------------------------------------------------------------
# Parameter sanitization
# ---------------------------------------------------------------------------

def test_effort_xhigh_mapped_to_max():
    body = {"model": "glm-5.1", "output_config": {"effort": "xhigh"}}
    result = sanitize_request_params(body)
    assert result["output_config"]["effort"] == "max"


def test_effort_high_unchanged():
    body = {"model": "glm-5.1", "output_config": {"effort": "high"}}
    result = sanitize_request_params(body)
    assert result["output_config"]["effort"] == "high"


def test_effort_unknown_falls_back():
    body = {"model": "glm-5.1", "output_config": {"effort": "ultra"}}
    result = sanitize_request_params(body)
    assert result["output_config"]["effort"] == "high"


def test_no_output_config():
    body = {"model": "glm-5.1", "messages": []}
    result = sanitize_request_params(body)
    assert "output_config" not in result


def test_custom_effort_map():
    body = {"model": "glm-5.1", "output_config": {"effort": "extreme"}}
    custom_map = {"extreme": "max"}
    result = sanitize_request_params(body, effort_map=custom_map)
    assert result["output_config"]["effort"] == "max"


# ---------------------------------------------------------------------------
# Effort map parsing
# ---------------------------------------------------------------------------

def test_parse_effort_map():
    result = parse_effort_map("xhigh=max,high=high")
    assert result == {"xhigh": "max", "high": "high"}


def test_parse_effort_map_with_spaces():
    result = parse_effort_map(" xhigh = max , high = high ")
    assert result == {"xhigh": "max", "high": "high"}


def test_parse_effort_map_invalid_entry_skipped():
    result = parse_effort_map("xhigh=max,badentry,high=high")
    assert result == {"xhigh": "max", "high": "high"}


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    tests = [
        test_anthropic_image_block,
        test_openai_image_url_block,
        test_data_uri_in_string,
        test_text_only,
        test_empty_messages,
        test_string_content,
        test_tool_result_no_image,
        test_tool_result_with_image,
        test_deeply_nested_no_image,
        test_json_types_no_image,
        test_effort_xhigh_mapped_to_max,
        test_effort_high_unchanged,
        test_effort_unknown_falls_back,
        test_no_output_config,
        test_custom_effort_map,
        test_parse_effort_map,
        test_parse_effort_map_with_spaces,
        test_parse_effort_map_invalid_entry_skipped,
    ]

    passed = failed = 0
    for test in tests:
        try:
            test()
            print(f"  PASS: {test.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"  FAIL: {test.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"  ERROR: {test.__name__}: {e}")
            failed += 1

    print(f"\n{passed} passed, {failed} failed out of {len(tests)} tests")
    sys.exit(1 if failed else 0)
