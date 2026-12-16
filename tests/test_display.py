from rdp_client.display import display_args, fit_desktop_size


def test_fit_desktop_size():
    assert fit_desktop_size(1283, 801) == (1280, 801)
    assert fit_desktop_size(10, 99999) == (200, 8192)


def test_display_args_at_150_percent():
    assert display_args((1440, 960), 1.5) == (1440, 960, 254, 169, 0, 150, 140)
