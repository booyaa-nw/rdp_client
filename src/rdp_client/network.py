"""このPCのNIC情報と、接続先のMACアドレスの取得（Windows）。"""

import ctypes
import socket

from PySide6.QtNetwork import QAbstractSocket, QNetworkInterface

_iphlpapi = ctypes.WinDLL("iphlpapi")


def broadcast_routes() -> list[tuple[str, str]]:
    """稼働中の各NICの (IPアドレス, ブロードキャストアドレス)。"""
    flag = QNetworkInterface.InterfaceFlag
    routes = []
    for interface in QNetworkInterface.allInterfaces():
        flags = interface.flags()
        if not flags & flag.IsRunning or flags & flag.IsLoopBack:
            continue
        for entry in interface.addressEntries():
            if entry.ip().protocol() != QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
                continue
            if not entry.broadcast().isNull():
                routes.append((entry.ip().toString(), entry.broadcast().toString()))
    return routes


def lookup_mac(host: str) -> bytes | None:
    """ARPで調べる。同じセグメントにいて起動中の相手だけ取得できる。"""
    try:
        address = socket.inet_aton(socket.gethostbyname(host))
    except OSError:
        return None
    buffer = (ctypes.c_ubyte * 6)()
    length = ctypes.c_ulong(6)
    destination = ctypes.c_ulong(int.from_bytes(address, "little"))
    result = _iphlpapi.SendARP(destination, 0, ctypes.byref(buffer), ctypes.byref(length))
    return bytes(buffer) if result == 0 and length.value == 6 else None
