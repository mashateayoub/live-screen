"""A small GTK window for accessibility tests. Run with the system python3 (it has PyGObject)."""

import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

marker = sys.argv[1]  # a file to create when Save is pressed

# A second window of the same program, underneath the first. Its controls must stay out.
sibling = Gtk.Window(title="Sibling")
sibling.set_default_size(300, 200)
sibling.move(100, 100)
sibling.add(Gtk.Button(label="Secret"))
sibling.show_all()

win = Gtk.Window(title="Controls Test")
win.set_default_size(300, 200)
win.move(100, 100)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
win.add(box)
save = Gtk.Button(label="Save")
save.connect("clicked", lambda _b: open(marker, "w").write("saved"))
box.add(save)
box.add(Gtk.Entry())
off = Gtk.Button(label="Disabled")
off.set_sensitive(False)
box.add(off)
# A button that turns into something else the moment the pointer reaches it.
shifty = Gtk.Button(label="Shifty")
shifty.connect("enter-notify-event", lambda b, _e: b.set_label("Delete"))
shifty.connect("clicked", lambda _b: open(marker + ".shifty", "w").write("pressed"))
box.add(shifty)
win.connect("destroy", Gtk.main_quit)
win.show_all()
Gtk.main()
