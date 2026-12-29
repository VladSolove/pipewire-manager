#!/usr/bin/env python3
import shutil
import sys
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

import core
from ui import PipeWireManagerWindow


def main():
    for cmd in ("pw-dump", "pw-link", "pactl"):
        if shutil.which(cmd) is None:
            print(f"Missing required utility: {cmd}", file=sys.stderr)
            sys.exit(1)
    core.init_env()

    if len(sys.argv) >= 3 and sys.argv[1] == "--apply-preset":
        ok, err = core.apply_preset(sys.argv[2])
        if not ok:
            print(f"Failed to apply preset '{sys.argv[2]}': {err}", file=sys.stderr)
            sys.exit(1)
        return

    win = PipeWireManagerWindow()
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
