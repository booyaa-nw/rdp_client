import json

import pytest

from rdp_client.profiles import DriveMode, Profile, ProfileStore, ResizeMode


def test_round_trip_and_sort(tmp_path):
    path = tmp_path / "sub" / "profiles.json"
    store = ProfileStore(path)
    store.put(Profile(name="b", host="h1", drive_mode=DriveMode.SELECTED, drives=["D:"]))
    store.put(Profile(name="A", host="h2", resize_mode=ResizeMode.SCROLL))
    loaded = ProfileStore(path)
    loaded.load()
    assert [p.name for p in loaded.profiles] == ["A", "b"]
    assert loaded.profiles == store.profiles
    assert loaded.profiles[0].resize_mode is ResizeMode.SCROLL


def test_put_replaces_same_id_and_remove(tmp_path):
    store = ProfileStore(tmp_path / "p.json")
    profile = Profile(host="old")
    store.put(profile)
    store.put(Profile(host="new", id=profile.id))
    assert [p.host for p in store.profiles] == ["new"]
    store.remove(profile.id)
    assert json.loads(store.path.read_text(encoding="utf-8"))["profiles"] == []


def test_unknown_and_missing_keys():
    profile = Profile.from_dict({"host": "h", "future_option": 1})
    assert profile.host == "h" and profile.port == 3389


@pytest.mark.parametrize("text", ["{broken", "[]", '{"profiles": [{"resize_mode": "x"}]}'])
def test_broken_file_is_reported_and_kept(tmp_path, text):
    path = tmp_path / "p.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        ProfileStore(path).load()
    assert path.read_text(encoding="utf-8") == text


def test_password_is_not_a_profile_field():
    assert not [name for name in Profile.__dataclass_fields__ if "password" in name]


@pytest.mark.parametrize(
    ("user", "expected"), [("u", ("", "u")), ("DOM\\u", ("DOM", "u")), ("u@dom", ("", "u@dom"))]
)
def test_split_user(user, expected):
    assert Profile(user=user).split_user() == expected
