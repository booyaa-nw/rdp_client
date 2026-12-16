"""Wake On LAN（OS非依存）。"""

import re
import socket
from collections.abc import Iterable


def parse_mac(text: str) -> bytes:
    """AA:BB:.. / AA-BB-.. / AABB.CCDD.EEFF / 区切りなし を受け付ける。"""
    digits = re.sub(r"[:\-.\s]", "", text)
    if not re.fullmatch(r"[0-9A-Fa-f]{12}", digits):
        raise ValueError(f"MACアドレスの形式が正しくありません: {text}")
    return bytes.fromhex(digits)


def format_mac(mac: bytes) -> str:
    return mac.hex(":").upper()


def magic_packet(mac: bytes) -> bytes:
    return b"\xff" * 6 + mac * 16


def send(mac: bytes, routes: Iterable[tuple[str, str]], port: int = 9) -> list[str]:
    """routes の (送信元IP, 宛先IP) それぞれへ送り、送れた宛先を返す。

    宛先を255.255.255.255だけにすると、Windowsは優先度が最も高いNICからしか送らない。
    そのためNICごとに送信元を指定する。送信元が空なら経路はOSに任せる。
    """
    packet = magic_packet(mac)
    sent = []
    for source, destination in routes:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            try:
                sock.bind((source, 0))
                sock.sendto(packet, (destination, port))
            except OSError:
                continue  # 使えないNICがあっても、ほかのNICからは送る
            sent.append(destination)
    return sent
