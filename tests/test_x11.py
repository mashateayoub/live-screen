from live_screen.screen import LiveScreen


def test_captures_the_x11_display(x11):
    root = x11.screen().root
    window = root.create_window(
        100, 100, 400, 300, 0, x11.screen().root_depth,
        background_pixel=0xFF0000, override_redirect=True,
    )  # fmt: skip
    window.map()
    x11.sync()
    frame = LiveScreen().read()
    assert frame.image.size == (1280, 800)
    assert frame.image.getpixel((200, 200)) == (255, 0, 0)
    assert frame.image.getpixel((50, 50)) == (0, 0, 0)
    window.destroy()
    x11.sync()
