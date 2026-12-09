import ctypes
import sys
import unittest
from unittest.mock import patch

from app import App


class WindowControlsTests(unittest.TestCase):
    def test_controls_fullscreen_resize_and_workspace_visibility(self):
        with patch.object(App, 'refresh'), patch.object(App, 'monitor_resources'), \
                patch.object(App, 'start_bridge'), patch.object(App, 'load_startup_model'):
            app = App()
            try:
                app.update()
                self.assertFalse(app.overrideredirect())
                self.assertEqual(tuple(map(bool, app.resizable())), (True, True))
                self.assertTrue(app.resize_grip.winfo_ismapped())
                if sys.platform == 'win32':
                    user = ctypes.windll.user32
                    user.GetParent.argtypes = [ctypes.c_void_p]
                    user.GetParent.restype = ctypes.c_void_p
                    user.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
                    hwnd = user.GetParent(app.winfo_id())
                    style = user.GetWindowLongW(hwnd, -16)
                    # Native caption, system menu, resize frame, min/max buttons.
                    self.assertEqual(style & 0x00CF0000, 0x00CF0000)
                app.geometry('1200x700')
                app.update()
                self.assertEqual((app.winfo_width(), app.winfo_height()), (1200, 700))
                app.geometry('1450x850')
                app.update()
                self.assertEqual((app.winfo_width(), app.winfo_height()), (1450, 850))
                app.management_toggle.invoke()
                app.update()
                self.assertTrue(app.close_button.winfo_ismapped())
                if sys.platform == 'win32':
                    app.maximize_button.invoke()
                    app.update()
                    self.assertEqual(app.state(), 'zoomed')
                    app.maximize_button.invoke()
                    app.update()
                    self.assertEqual(app.state(), 'normal')
                app.fullscreen_button.invoke()
                app.update()
                self.assertTrue(app.attributes('-fullscreen'))
                self.assertTrue(app.close_button.winfo_ismapped())
                app.event_generate('<Escape>')
                app.update()
                self.assertFalse(app.attributes('-fullscreen'))
                app.tray_icon = None
                with patch.object(app, 'close') as close:
                    app.close_button.invoke()
                    close.assert_called_once()
            finally:
                app.closed = True
                app.monitor_stop.set()
                for callback in app.tk.call('after', 'info'):
                    app.after_cancel(callback)
                app.destroy()
