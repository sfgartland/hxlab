from hxlab import paths


def test_repo_dir_under_xdg_data(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert paths.repo_dir() == tmp_path / "hxlab" / "helix.git"


def test_channels_dir_is_inside_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert paths.channels_dir() == paths.data_dir() / "channels"
    assert paths.channels_dir().is_dir()


def test_log_dir_under_xdg_state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert paths.log_dir() == tmp_path / "hxlab" / "log"
