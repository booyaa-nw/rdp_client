import pytest

from rdp_client.keymap import (
    VK_PACKET,
    WM_KEYDOWN,
    WM_KEYUP,
    is_printable,
    normalize_text,
    packet_lparam,
    packet_messages,
    should_try_unicode,
    utf16_units,
)


def test_utf16_units_splits_surrogate_pair():
    assert utf16_units("あ😀") == [0x3042, 0xD83D, 0xDE00]


@pytest.mark.parametrize("unit", [0x40, 0x65E5, 0x8A9E, 0xFF01])
def test_lparam_keeps_char_in_high_word_as_signed_32bit(unit):
    value = packet_lparam(unit)
    assert -(1 << 31) <= value < 1 << 31
    assert (value & 0xFFFFFFFF) >> 16 == unit


def test_messages_are_down_up_pairs():
    messages = packet_messages("ab")
    assert [m[0] for m in messages] == [WM_KEYDOWN, WM_KEYUP] * 2
    assert {m[1] for m in messages} == {VK_PACKET}


@pytest.mark.parametrize(
    ("ctrl", "alt", "win", "expected"),
    [
        (False, False, False, True),
        (True, False, False, False),
        (False, True, False, False),
        (False, False, True, False),
        (True, True, False, True),  # AltGr
    ],
)
def test_shortcuts_stay_as_scancode(ctrl, alt, win, expected):
    assert should_try_unicode(0x41, ctrl=ctrl, alt=alt, win=win) is expected


@pytest.mark.parametrize("vk", [0x20, 0x60, 0x6F, VK_PACKET])
def test_layout_independent_keys_stay_as_scancode(vk):
    assert not should_try_unicode(vk, ctrl=False, alt=False, win=False)


def test_is_printable():
    assert is_printable("@") and is_printable("¥")
    assert not any(is_printable(c) for c in ("", "\r", "\t", "\x08", "\x1b", "\x7f"))


def test_normalize_text():
    assert normalize_text("a\r\nb\nc") == "a\rb\rc"


@pytest.mark.parametrize(("text", "vk", "scan"), [("\r", 0x0D, 0x1C), ("\t", 0x09, 0x0F)])
def test_enter_and_tab_are_sent_as_normal_keys(text, vk, scan):
    (down, down_vk, down_lparam), (up, up_vk, up_lparam) = packet_messages(text)
    assert (down, down_vk, up, up_vk) == (WM_KEYDOWN, vk, WM_KEYUP, vk)
    assert down_lparam == scan << 16 | 1
    assert up_lparam & 0xFFFFFFFF == 0xC0000000 | scan << 16 | 1
