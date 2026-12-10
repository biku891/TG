"""
Unit tests for authentication module.
"""
from __future__ import annotations

import pytest

from token_governor.auth import (
    extract_api_key_from_headers,
    extract_api_key_from_query,
    verify_api_key,
)
from token_governor.exceptions import AuthenticationError


class TestVerifyApiKey:
    def test_valid_key_passes(self) -> None:
        verify_api_key("my-secret-key", "my-secret-key", auth_enabled=True)

    def test_invalid_key_raises(self) -> None:
        with pytest.raises(AuthenticationError):
            verify_api_key("wrong-key", "correct-key", auth_enabled=True)

    def test_missing_key_raises(self) -> None:
        with pytest.raises(AuthenticationError):
            verify_api_key(None, "correct-key", auth_enabled=True)

    def test_auth_disabled_allows_any(self) -> None:
        verify_api_key(None, "correct-key", auth_enabled=False)
        verify_api_key("wrong-key", "correct-key", auth_enabled=False)

    def test_no_expected_key_allows_any(self) -> None:
        verify_api_key("anything", None, auth_enabled=True)


class TestExtractApiKey:
    def test_extract_from_headers_case_insensitive(self) -> None:
        key = extract_api_key_from_headers({"x-tg-api-key": "abc123"})
        assert key == "abc123"

    def test_extract_from_headers_mixed_case(self) -> None:
        key = extract_api_key_from_headers({"X-TG-API-Key": "abc123"})
        assert key == "abc123"

    def test_extract_missing_header(self) -> None:
        key = extract_api_key_from_headers({"Authorization": "Bearer xyz"})
        assert key is None

    def test_extract_from_query_string(self) -> None:
        key = extract_api_key_from_query("foo=bar&api_key=secret42")
        assert key == "secret42"

    def test_extract_missing_query(self) -> None:
        key = extract_api_key_from_query("foo=bar")
        assert key is None
