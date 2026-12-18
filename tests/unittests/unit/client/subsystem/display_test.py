#!/usr/bin/env python3
# This file is part of Xpra.
# Copyright (C) 2019 Antoine Martin <antoine@xpra.org>
# Xpra is released under the terms of the GNU GPL v2, or, at your option, any
# later version. See the file COPYING for details.

import unittest
from types import ModuleType
from unittest.mock import Mock, patch

from xpra.util.objects import AdHocStruct
from unit.test_util import silence_info
from unit.process_test_util import DisplayContext
from unit.client.subsystem.clientmixintest_util import ClientMixinTest


class DisplayClientTest(ClientMixinTest):

    def test_screen_topology_signature_ignores_workarea(self):
        from xpra.client.subsystem.display import DisplayClient

        settings = (
            3840, 2160,
            (("screen", 3840, 2160, 700, 400,
              (("monitor", 0, 0, 3840, 2160, 700, 400, 0, 60, 3840, 1988),),
              0, 60, 3840, 1988),),
            1, (), 3840, 2160, 144, 144, 60,
            {0: {"geometry": (0, 0, 3840, 2160), "scale-factor": 2}},
        )
        dock_resized = settings[:2] + (
            (("screen", 3840, 2160, 700, 400,
              (("monitor", 0, 0, 3840, 2160, 700, 400, 0, 60, 3840, 1990),),
              0, 60, 3840, 1990),),
        ) + settings[3:]
        self.assertEqual(
            DisplayClient._screen_topology_signature(settings),
            DisplayClient._screen_topology_signature(dock_resized),
        )

    def test_screen_topology_signature_detects_geometry_change(self):
        from xpra.client.subsystem.display import DisplayClient

        settings = (
            3840, 2160,
            (("screen", 3840, 2160, 700, 400,
              (("monitor", 0, 0, 1920, 1080, 700, 400),
               ("monitor-2", 1920, 0, 1920, 1080, 700, 400)),
              0, 0, 3840, 2160),),
            1, (), 3840, 2160, 144, 144, 60,
            {0: {"geometry": (0, 0, 3840, 2160), "scale-factor": 2}},
        )
        moved = settings[:2] + (
            (("screen", 3840, 2160, 700, 400,
              (("monitor", 0, 0, 1280, 1080, 700, 400),
               ("monitor-2", 1280, 0, 2560, 1080, 700, 400)),
              0, 0, 3840, 2160),),
        ) + settings[3:]
        self.assertNotEqual(
            DisplayClient._screen_topology_signature(settings),
            DisplayClient._screen_topology_signature(moved),
        )

    def test_display(self):
        with DisplayContext():
            from xpra.client.subsystem import display  # pylint: disable=import-outside-toplevel
            def _DisplayClient():
                dc = display.DisplayClient()
                dc.after_handshake = Mock()
                def get_root_size():
                    return 1024, 768
                dc.get_root_size = get_root_size
                def get_screen_sizes(*_args):
                    return ((1024, 768),)
                dc.get_screen_sizes = get_screen_sizes
                return dc
            opts = AdHocStruct()
            opts.desktop_fullscreen = False
            opts.desktop_scaling = False
            opts.dpi = 144
            opts.refresh_rate = "20"
            with silence_info(display):
                self._test_mixin_class(_DisplayClient, opts, {
                    "display" : ":999",
                    "desktop_size" : (1024, 768),
                    "max_desktop_size" : (3840, 2160),
                    "actual_desktop_size" : (1024, 768),
                    "resize_screen" : True,
                    })


class DisplayEventsTest(unittest.TestCase):

    def setUp(self):
        from xpra.client.subsystem import display
        from xpra.client.subsystem.window import WindowClient

        class Client(display.DisplayClient):
            reinit_windows = WindowClient.reinit_windows
            send_refresh_all = WindowClient.send_refresh_all
            send_refresh = WindowClient.send_refresh

        with patch.object(display, "check_display"):
            self.client = Client()
        self.client._protocol = Mock(is_closed=Mock(return_value=False))
        self.client._id_to_window = {1: object()}
        self.client._suspended_at = 0
        self.client.server_packet_types = ("configure-display",)
        self.client.get_icc_info = Mock(return_value={})
        self.client.get_display_icc_info = Mock(return_value={})
        self.client.set_max_packet_size = Mock()
        self.client.reinit_window = Mock()
        self.client.reinit_window_icons = Mock()
        self.client.send = Mock()
        self.client.after_handshake = Mock()
        self.client.dpi = 96
        self.client.get_root_size = Mock()
        self.client.get_screen_sizes = Mock()
        self.client.get_monitors_info = Mock(return_value={})
        self.client.get_vrefresh = Mock(return_value=60)
        for name, value in (
            ("OSX", True), ("MONITOR_CHANGE_REINIT", True),
            ("get_number_of_desktops", Mock(return_value=1)),
            ("get_desktop_names", Mock(return_value=())),
        ):
            override = patch.object(display, name, value)
            override.start()
            self.addCleanup(override.stop)
        self.set_layout(1024)
        # Stand in for the layout captured by the full hello.
        self.client._last_screen_settings = self.client.get_screen_settings()
        self.delegate = Mock()
        darwin_events = ModuleType("xpra.platform.darwin.events")
        darwin_events.get_app_delegate = Mock(return_value=self.delegate)
        events = patch.dict("sys.modules", {darwin_events.__name__: darwin_events})
        events.start()
        self.addCleanup(events.stop)
        self.timers = {}
        self.timer_id = 0
        for name, callback in (("timeout_add", self.add_timer), ("source_remove", self.timers.pop)):
            override = patch.object(display.GLib, name, callback)
            override.start()
            self.addCleanup(override.stop)
        self.addCleanup(self.client.cleanup)

    def set_layout(self, width):
        height = 768
        self.client.get_root_size.return_value = (width, height)
        self.client.get_screen_sizes.return_value = (
            ("screen", width, height, 350, 200,
             (("monitor", 0, 0, width, height, 350, 200),), 0, 0, width, height),
        )

    def add_timer(self, _delay, callback, *args):
        self.timer_id += 1
        self.timers[self.timer_id] = (callback, args)
        return self.timer_id

    def run_timer(self):
        self.assertEqual(len(self.timers), 1)
        callback, args = self.timers.popitem()[1]
        callback(*args)

    def packet_types(self):
        return [call.args[0] for call in self.client.send.call_args_list]

    def init_display(self):
        opts = AdHocStruct()
        opts.desktop_fullscreen = False
        opts.desktop_scaling = "no"
        opts.refresh_rate = "auto"
        opts.dpi = 96
        self.client.init(opts)

    def test_macos_ignores_startup_changes_without_replaying_them(self):
        self.init_display()
        self.set_layout(1440)
        self.client.screen_size_changed()
        self.delegate.add_handler.assert_not_called()
        self.client.after_handshake.assert_not_called()
        self.assertEqual(self.timers, {})
        self.client.send.assert_not_called()

        self.client.startup_complete()
        self.delegate.add_handler.assert_called_once_with("screen-change", self.client.screen_size_changed)
        self.assertEqual(self.timers, {})
        self.client.send.assert_not_called()
        self.assertEqual(self.client._last_screen_settings[:2], (1024, 768))

    def test_unchanged_runtime_layout_does_not_sync_or_rebuild(self):
        self.client.startup_complete()
        self.client.screen_size_changed()
        self.run_timer()
        self.assertEqual(self.timers, {})
        self.client.send.assert_not_called()
        self.client.reinit_window.assert_not_called()

    def test_first_sample_without_baseline_only_syncs_layout(self):
        self.client._last_screen_settings = ()
        self.client.startup_complete()
        self.client.screen_size_changed()
        self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display"])
        self.assertEqual(self.timers, {})

    def schedule_hotplug(self):
        self.client.startup_complete()
        self.set_layout(1440)
        self.client.screen_size_changed()
        self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display"])

    def test_connected_hotplug_rebuilds_windows(self):
        self.schedule_hotplug()
        self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display", "buffer-refresh"])
        self.client.reinit_window.assert_called_once()
        self.client.reinit_window_icons.assert_called_once()

    def test_windows_hotplug_rebuilds_at_screen_sample(self):
        from xpra.client.subsystem import display

        with patch.object(display, "OSX", False), patch.object(display, "WIN32", True):
            self.init_display()
            self.set_layout(1440)
            self.client.screen_size_changed()
            self.assertEqual(self.timers, {})
            self.client.after_handshake.call_args.args[0]()
            self.client.screen_size_changed()
            self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display", "buffer-refresh"])
        self.assertEqual(self.timers, {})
        self.client.reinit_window.assert_called_once()

    def test_linux_hotplug_default_only_syncs_layout(self):
        from xpra.client.subsystem import display

        with patch.object(display, "OSX", False), patch.object(display, "MONITOR_CHANGE_REINIT", False):
            self.init_display()
            self.client.after_handshake.call_args.args[0]()
            self.set_layout(1440)
            self.client.screen_size_changed()
            self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display"])
        self.assertEqual(self.timers, {})
        self.client.reinit_window.assert_not_called()

    def notify_hotplug_before_first_window(self):
        self.client.startup_complete()
        window = self.client._id_to_window.pop(1)
        self.set_layout(1440)
        self.client.screen_size_changed()
        self.client.send.assert_not_called()
        return window

    def test_hotplug_rebuilds_window_created_while_coordinates_settle(self):
        window = self.notify_hotplug_before_first_window()
        self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display"])
        self.client._id_to_window[1] = window
        self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display", "buffer-refresh"])
        self.client.reinit_window.assert_called_once_with(1, window, None)

    def test_hotplug_only_syncs_layout_when_no_windows_exist_at_reinit(self):
        self.notify_hotplug_before_first_window()
        self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display"])
        self.run_timer()
        self.assertEqual(self.timers, {})
        self.assertEqual(self.packet_types(), ["configure-display"])
        self.client.reinit_window.assert_not_called()

    def test_reinit_rechecks_connection_and_windows(self):
        self.schedule_hotplug()
        callback, args = next(iter(self.timers.values()))
        protocol = self.client._protocol
        protocol.is_closed.return_value = True
        callback(*args)
        protocol.is_closed.return_value = False
        self.client._protocol = Mock(is_closed=Mock(return_value=False))
        self.client.startup_complete()
        callback(*args)
        self.client._protocol = self.client._display_protocol = protocol
        self.client._id_to_window.clear()
        self.run_timer()
        self.assertEqual(self.packet_types(), ["configure-display"])
        self.client.reinit_window.assert_not_called()

    def test_cleanup_cancels_pending_timers(self):
        self.schedule_hotplug()
        self.client.screen_size_changed()
        callbacks = tuple(self.timers.values())
        self.assertEqual(len(callbacks), 2)
        self.client.cleanup()
        self.assertEqual(self.timers, {})
        self.delegate.remove_handler.assert_called_once_with("screen-change", self.client.screen_size_changed)
        for callback, args in callbacks:
            callback(*args)
        self.client.screen_size_changed()
        self.assertEqual(self.timers, {})
        self.assertEqual(self.packet_types(), ["configure-display"])

    def test_cleanup_prevents_late_startup_from_registering_listener(self):
        self.init_display()
        self.client.cleanup()
        self.client.startup_complete()
        self.delegate.add_handler.assert_not_called()
        self.client.send.assert_not_called()


def main():
    unittest.main()


if __name__ == '__main__':
    main()
