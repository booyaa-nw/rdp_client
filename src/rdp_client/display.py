"""リモート画面のサイズ計算（OS非依存）。"""

_MIN, _MAX = 200, 8192


def fit_desktop_size(width: int, height: int) -> tuple[int, int]:
    """RDPの制約（200〜8192）に収める。幅はコントロールが4の倍数に切り捨てるので合わせる。"""
    width = min(max(width, _MIN), _MAX)
    height = min(max(height, _MIN), _MAX)
    return width - width % 4, height


def display_args(size: tuple[int, int], ratio: float) -> tuple[int, ...]:
    """UpdateSessionDisplaySettings の引数を組み立てる。ratioは表示倍率(1.5 = 150%)。"""
    scale = min(max(round(ratio * 100), 100), 500)
    device_scale = 180 if scale >= 180 else 140 if scale >= 140 else 100
    millimeters = [round(pixels / (96 * ratio) * 25.4) for pixels in size]
    return (*size, *millimeters, 0, scale, device_scale)
