"""The window the benchmark acts on: a text field and a Send button.

Run with the system python3 (it has PyGObject). Writes the field's text to the
file named in argv[1] when Send is pressed, which is how a run is judged.
"""

import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

win = Gtk.Window(title="Latency bench")
win.set_default_size(600, 160)
win.move(340, 300)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20, border_width=20)
entry = Gtk.Entry(placeholder_text="type here")
send = Gtk.Button(label="Send")
send.connect("clicked", lambda _b: open(sys.argv[1], "w").write(entry.get_text()))
box.add(entry)
box.add(send)
win.add(box)
send.set_can_focus(True)
win.show_all()
send.grab_focus()  # so the agent has to click the field
print("ready", flush=True)
Gtk.main()
