"""接続先の設定と、その保存（OS非依存）。パスワードはここには含めない。"""

import json
import os
import uuid
from dataclasses import asdict, dataclass, field, fields
from enum import StrEnum
from pathlib import Path

_FORMAT_VERSION = 1


class ResizeMode(StrEnum):
    DYNAMIC = "dynamic"
    RECONNECT = "reconnect"
    SCROLL = "scroll"
    SCALE = "scale"


class DriveMode(StrEnum):
    NONE = "none"
    ALL = "all"
    SELECTED = "selected"


class AudioMode(StrEnum):
    LOCAL = "local"
    REMOTE = "remote"
    NONE = "none"


class GatewayMode(StrEnum):
    NONE = "none"
    ALWAYS = "always"
    DETECT = "detect"


@dataclass
class Profile:
    name: str = ""
    host: str = ""
    port: int = 3389
    user: str = ""  # ユーザ名 または ドメイン\ユーザ名
    # 画面
    resize_mode: ResizeMode = ResizeMode.DYNAMIC
    width: int = 1920
    height: int = 1080
    color_depth: int = 32
    # 入力
    unicode_keys: bool = True
    windows_keys: bool = True
    # 共有
    clipboard: bool = True
    drive_mode: DriveMode = DriveMode.NONE
    drives: list[str] = field(default_factory=list)  # ["C:", "D:"]
    printers: bool = False
    smart_cards: bool = False
    ports: bool = False
    audio: AudioMode = AudioMode.LOCAL
    microphone: bool = False
    # 詳細
    nla: bool = True
    auth_level: int = 2  # 0: 確認しない  1: 検証できなければ接続しない  2: 警告する
    admin_session: bool = False
    auto_reconnect: bool = True
    wallpaper: bool = True
    font_smoothing: bool = True
    animations: bool = True
    gateway_mode: GatewayMode = GatewayMode.NONE
    gateway_host: str = ""
    # Wake On LAN
    mac: str = ""
    wol_address: str = ""  # 空なら、このPCの全NICからブロードキャストする
    wol_port: int = 9
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def title(self) -> str:
        return self.name or self.host

    def split_user(self) -> tuple[str, str]:
        """(ドメイン, ユーザ名) を返す。"""
        domain, _, user = self.user.rpartition("\\")
        return domain, user

    @classmethod
    def from_dict(cls, data: dict) -> Profile:
        """未知の項目は無視し、無い項目は既定値にする（版が違うファイルも読めるように）。"""
        known = {item.name for item in fields(cls)}
        profile = cls(**{key: value for key, value in data.items() if key in known})
        profile.resize_mode = ResizeMode(profile.resize_mode)
        profile.drive_mode = DriveMode(profile.drive_mode)
        profile.audio = AudioMode(profile.audio)
        profile.gateway_mode = GatewayMode(profile.gateway_mode)
        return profile


def default_path() -> Path:
    """接続先のIPなどを含むため、リポジトリの外に置く。"""
    override = os.environ.get("RDP_CLIENT_HOME")
    base = Path(override) if override else Path(os.environ["APPDATA"]) / "rdp_client"
    return base / "profiles.json"


class ProfileStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.profiles: list[Profile] = []

    def load(self) -> None:
        """読み込む。壊れている場合はValueError（上書きで失わないよう、呼び出し側で止める）。"""
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.profiles = [Profile.from_dict(item) for item in data["profiles"]]
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ValueError(f"{self.path} を読み込めません: {error}") from error

    def put(self, profile: Profile) -> None:
        """追加、または同じidのものを置き換えて保存する。"""
        others = [item for item in self.profiles if item.id != profile.id]
        self._save([*others, profile])

    def remove(self, profile_id: str) -> None:
        self._save([item for item in self.profiles if item.id != profile_id])

    def _save(self, profiles: list[Profile]) -> None:
        profiles = sorted(profiles, key=lambda item: item.title.casefold())
        data = {"version": _FORMAT_VERSION, "profiles": [asdict(item) for item in profiles]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 書き込み途中で止まっても元のファイルが残るように、別名で書いてから置き換える
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)
        self.profiles = profiles
