"""Phase 2 — Content-Length framing / JSON-RPC 2.0 protocol tests."""

from __future__ import annotations

import pytest

from blender_mcp import protocol


pytestmark = pytest.mark.phase2


class TestRoundtrip:
    def test_request_roundtrip(self) -> None:
        msg = {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"x": 1}}
        dec = protocol.FrameDecoder()
        dec.feed(protocol.encode_message(msg))
        assert dec.decode_one() == msg
        assert dec.decode_one() is None

    def test_response_roundtrip(self) -> None:
        msg = protocol.success_response(7, {"pong": True})
        dec = protocol.FrameDecoder()
        dec.feed(protocol.encode_message(msg))
        assert dec.decode_one() == msg

    def test_error_roundtrip(self) -> None:
        msg = protocol.error_response(7, protocol.METHOD_NOT_FOUND, "nope")
        dec = protocol.FrameDecoder()
        dec.feed(protocol.encode_message(msg))
        assert dec.decode_one() == msg


class TestFraming:
    def test_header_case_insensitive(self) -> None:
        body = b'{"jsonrpc":"2.0","id":1,"method":"x"}'
        frame = f"content-length: {len(body)}\r\n\r\n".encode("ascii") + body
        dec = protocol.FrameDecoder()
        dec.feed(frame)
        assert dec.decode_one() == {"jsonrpc": "2.0", "id": 1, "method": "x"}

    def test_header_extra_whitespace(self) -> None:
        body = b'{"jsonrpc":"2.0","id":1,"method":"x"}'
        frame = f"Content-Length:   {len(body)}   \r\n\r\n".encode("ascii") + body
        dec = protocol.FrameDecoder()
        dec.feed(frame)
        assert dec.decode_one() == {"jsonrpc": "2.0", "id": 1, "method": "x"}

    def test_split_frame_buffered(self) -> None:
        msg = {"jsonrpc": "2.0", "id": 1, "method": "x"}
        frame = protocol.encode_message(msg)
        dec = protocol.FrameDecoder()
        dec.feed(frame[:10])
        assert dec.decode_one() is None
        dec.feed(frame[10:])
        assert dec.decode_one() == msg

    def test_two_frames_one_feed(self) -> None:
        a = {"jsonrpc": "2.0", "id": 1, "method": "a"}
        b = {"jsonrpc": "2.0", "id": 2, "method": "b"}
        dec = protocol.FrameDecoder()
        dec.feed(protocol.encode_message(a) + protocol.encode_message(b))
        assert dec.decode_one() == a
        assert dec.decode_one() == b
        assert dec.decode_one() is None

    def test_header_only_returns_none(self) -> None:
        dec = protocol.FrameDecoder()
        dec.feed(b"Content-Length: 10\r\n\r\n")
        assert dec.decode_one() is None  # body incomplete, no exception


class TestErrors:
    def test_malformed_json_raises_parse_error(self) -> None:
        frame = b"Content-Length: 3\r\n\r\n{[}"
        dec = protocol.FrameDecoder()
        dec.feed(frame)
        with pytest.raises(protocol.ProtocolError) as excinfo:
            dec.decode_one()
        assert excinfo.value.code == protocol.PARSE_ERROR

    def test_missing_content_length_raises(self) -> None:
        frame = b"X-Other: 1\r\n\r\n{}"
        dec = protocol.FrameDecoder()
        dec.feed(frame)
        with pytest.raises(protocol.ProtocolError) as excinfo:
            dec.decode_one()
        assert excinfo.value.code == protocol.PARSE_ERROR

    def test_invalid_content_length_raises(self) -> None:
        frame = b"Content-Length: abc\r\n\r\n{}"
        dec = protocol.FrameDecoder()
        dec.feed(frame)
        with pytest.raises(protocol.ProtocolError) as excinfo:
            dec.decode_one()
        assert excinfo.value.code == protocol.PARSE_ERROR
