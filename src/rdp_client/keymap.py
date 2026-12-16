"""キー入力をUnicodeで送るかどうかの判定と、ウィンドウメッセージの組み立て（OS非依存）。"""

VK_PACKET = 0xE7
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101

_VK_SPACE = 0x20
_VK_NUMPAD0 = 0x60
_VK_DIVIDE = 0x6F
_CONTROL_KEYS = {"\r": (0x0D, 0x1C), "\t": (0x09, 0x0F)}  # 文字: (仮想キー, スキャンコード)


def utf16_units(text: str) -> list[int]:
    """文字列をUTF-16のコード単位に分解する（絵文字などはサロゲートペアになる）。"""
    raw = text.encode("utf-16-le", "surrogatepass")
    return [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]


def packet_lparam(unit: int) -> int:
    """VK_PACKETのlParam。mstscaxは上位16bitをUnicode文字として送信する。"""
    value = (unit << 16) | 1
    return value - (1 << 32) if value >= 1 << 31 else value


def packet_messages(text: str) -> list[tuple[int, int, int]]:
    """textを送るための (message, wParam, lParam) の並びを返す。

    EnterとTabは、Unicodeで送ると無視するアプリがあるため通常のキーとして送る。
    """
    if text in _CONTROL_KEYS:
        vk, scan = _CONTROL_KEYS[text]
        down = (scan << 16) | 1
        return [(WM_KEYDOWN, vk, down), (WM_KEYUP, vk, down - (1 << 30))]
    return [
        (message, VK_PACKET, packet_lparam(unit))
        for unit in utf16_units(text)
        for message in (WM_KEYDOWN, WM_KEYUP)
    ]


def should_try_unicode(vk: int, *, ctrl: bool, alt: bool, win: bool) -> bool:
    """文字への変換を試すキーか。ショートカットや制御キーはスキャンコードのまま送る。"""
    if win or ctrl != alt:  # Ctrl+Alt の同時押しは AltGr として扱う
        return False
    # スペースとテンキーは配列に左右されないので、スキャンコードのままにする
    return vk not in (_VK_SPACE, VK_PACKET) and not _VK_NUMPAD0 <= vk <= _VK_DIVIDE


def is_printable(text: str) -> bool:
    return bool(text) and all(c >= " " and not "\x7f" <= c <= "\x9f" for c in text)


def normalize_text(text: str) -> str:
    """まとめて送る文字列の改行をEnter(CR)に揃える。"""
    return text.replace("\r\n", "\r").replace("\n", "\r")
