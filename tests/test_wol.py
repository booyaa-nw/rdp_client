import socket

import pytest

from rdp_client.wol import format_mac, magic_packet, parse_mac, send

_MAC = bytes.fromhex("0011223344ff")


@pytest.mark.parametrize(
    "text", ["00:11:22:33:44:ff", "00-11-22-33-44-FF", "0011.2233.44ff", "0011223344FF"]
)
def test_parse_mac(text):
    assert parse_mac(text) == _MAC
    assert format_mac(_MAC) == "00:11:22:33:44:FF"


@pytest.mark.parametrize("text", ["", "00:11:22:33:44", "00:11:22:33:44:gg"])
def test_parse_mac_rejects(text):
    with pytest.raises(ValueError):
        parse_mac(text)


def test_send_delivers_packet_and_skips_unusable_source():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(2)
        routes = [("192.0.2.1", "192.0.2.255"), ("127.0.0.1", "127.0.0.1")]
        assert send(_MAC, routes, receiver.getsockname()[1]) == ["127.0.0.1"]
        assert receiver.recv(200) == magic_packet(_MAC) == b"\xff" * 6 + _MAC * 16
