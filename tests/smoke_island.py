"""Isolated GTK and real session bus. Do not contact providers or a running desktop."""
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

if os.environ.get("QUOTA_ISOLATED_TEST") != "1":
    raise SystemExit("Run under a private dbus-run-session and Xvfb")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import quota_pill as q
from gi.repository import GLib, Gio

bridge = q.IslandPlacement
bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
xml = f"""<node><interface name="{bridge.IFACE}">
<method name="UpsertActivity"><arg type="s" direction="in"/><arg type="s" direction="in"/>
<arg type="b" direction="out"/></method>
<method name="ClearActivity"><arg type="s" direction="in"/><arg type="b" direction="out"/></method>
</interface></node>"""
calls = []


def method(conn, sender, path, iface, name, args, invocation):
    assert args.unpack()[0] == bridge.APP
    calls.append(name)
    invocation.return_value(GLib.Variant("(b)", (True,)))


def wait(predicate):
    deadline = time.monotonic() + 6
    ctx = GLib.MainContext.default()
    while time.monotonic() < deadline:
        while ctx.pending():
            ctx.iteration(False)
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError((calls, pill.get_visible(), pill.island.connected))


def own():
    return Gio.bus_own_name_on_connection(bus, bridge.NAME, Gio.BusNameOwnerFlags.NONE, None, None)


def action(name):
    bus.emit_signal(None, bridge.PATH, bridge.IFACE, "ActionInvoked",
                    GLib.Variant("(ss)", (bridge.APP, name)))


info = Gio.DBusNodeInfo.new_for_xml(xml)
registration = bus.register_object(bridge.PATH, info.interfaces[0], method, None, None)
with patch.object(q.QuotaPill, "refresh_async", return_value=True) as refresh:
    pill = q.QuotaPill()
    menu = pill.build_menu()
    submenu = next(item.get_submenu() for item in menu.get_children()
                   if hasattr(item, "get_label") and "摆放" in (item.get_label() or ""))
    dock = submenu.get_children()[0]
    assert dock.get_label() == "收起到灵动岛" and not dock.get_active()
    dock.set_active(True)
    assert pill.get_visible()
    owner = own()
    wait(lambda: not pill.get_visible())
    assert q.validate_and_load_config()["island"]
    action("next")
    wait(lambda: calls.count("UpsertActivity") == 2)
    before = refresh.call_count
    action("refresh")
    wait(lambda: refresh.call_count > before)
    Gio.bus_unown_name(owner)
    wait(pill.get_visible)
    assert pill.cfg["island"]
    owner = own()
    wait(lambda: not pill.get_visible())
    action("restore")
    wait(lambda: pill.get_visible() and "ClearActivity" in calls)
    assert not q.validate_and_load_config()["island"]
    assert pill.cfg["layout"] == "vertical"
    Gio.bus_unown_name(owner)
    bus.unregister_object(registration)
    pill.destroy()
print("GTK + D-Bus placement, changing subscriptions, refresh, reconnect and restore passed")
