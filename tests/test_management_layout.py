import unittest
from unittest.mock import patch

from app import App


class ManagementLayoutTests(unittest.TestCase):
    def test_collapse_expands_workspace_and_restore_keeps_state(self):
        with patch.object(App, 'refresh'), patch.object(App, 'monitor_resources'), \
                patch.object(App, 'start_bridge'), patch.object(App, 'load_startup_model'):
            app = App()
            try:
                app.geometry('1800x1400')
                app.notebook.select(app.catalog_tab)
                app.query.set('gemma4')
                app.target.set('gemma4:12b')
                app.results.insert('', 'end', values=('gemma4:12b', 'FIT', '7.7GB'))
                app.update()
                original_height = app.notebook.winfo_height()
                original_top = app.notebook.winfo_y()
                panel_height = app.management_panel.winfo_height()
                for _ in range(3):
                    app.management_toggle.invoke()
                    app.update()
                    self.assertFalse(app.management_panel.winfo_ismapped())
                    self.assertTrue(app.management_toggle.winfo_ismapped())
                    self.assertTrue(app.model_selection_frame.winfo_ismapped())
                    self.assertEqual(app.notebook.winfo_height(), original_height + panel_height)
                    self.assertEqual(app.notebook.winfo_y(), original_top - panel_height)
                    self.assertEqual(app.notebook.select(), str(app.catalog_tab))
                    self.assertEqual(app.query.get(), 'gemma4')
                    self.assertEqual(app.target.get(), 'gemma4:12b')
                    self.assertEqual(len(app.results.get_children()), 1)
                    app.management_toggle.invoke()
                    app.update()
                    self.assertTrue(app.management_panel.winfo_ismapped())
                    self.assertEqual(app.notebook.winfo_height(), original_height)
                    self.assertEqual(app.notebook.winfo_y(), original_top)
                app.geometry('1380x780')
                app.management_toggle.invoke()
                app.update()
                self.assertTrue(app.results.winfo_ismapped())
                self.assertGreater(app.results.winfo_height(), 30)
            finally:
                app.closed = True
                app.monitor_stop.set()
                for callback in app.tk.call('after', 'info'):
                    app.after_cancel(callback)
                app.destroy()
