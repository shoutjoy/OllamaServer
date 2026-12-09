import tkinter as tk
import unittest
from tkinter import ttk
from unittest.mock import Mock, patch

from app import App


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class InstalledModelsTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.client = Mock()
        self.root.engine = 'ollama'
        self.root.client.get.return_value = {'models': [
            {'name': 'installed:4b', 'size': 2 * 1024 ** 3},
            {'name': 'installed:8b'},
        ]}
        self.root.job = lambda key, work, done: done(work())
        self.root.selected = tk.StringVar(self.root, value='current:1b')
        self.root.load_model = Mock()
        self.root.select_model = Mock()
        self.root.refresh = Mock()

    def tearDown(self):
        self.root.update_idletasks()
        self.root.destroy()

    def test_inventory_only_reads_tags_and_selection_does_not_load(self):
        App.show_installed_models(self.root)
        widgets = list(descendants(self.root))
        table = next(w for w in widgets if isinstance(w, ttk.Treeview))
        rows = table.get_children()
        self.assertEqual(table.item(rows[0], 'values'), ('installed:4b', '2.00 GB'))
        self.assertEqual(table.item(rows[1], 'values'), ('installed:8b', '정보 없음'))
        table.selection_set(rows[1])
        table.event_generate('<<TreeviewSelect>>')
        self.root.update()
        refresh = next(w for w in widgets if isinstance(w, ttk.Button) and w['text'] == '목록 새로고침')
        refresh.invoke()
        self.assertEqual(self.root.client.get.call_args_list, [
            unittest.mock.call('/api/tags'), unittest.mock.call('/api/tags')])
        self.root.client.post.assert_not_called()
        self.root.load_model.assert_not_called()
        self.root.select_model.assert_not_called()
        self.root.refresh.assert_not_called()
        self.assertEqual(self.root.selected.get(), 'current:1b')

    def test_offline_inventory_shows_error_and_can_retry(self):
        self.root.client.get.side_effect = OSError('offline')
        App.show_installed_models(self.root)
        widgets = list(descendants(self.root))
        label = next(w for w in widgets if isinstance(w, ttk.Label) and w['textvariable'])
        self.assertIn('조회 실패', self.root.getvar(str(label['textvariable'])))
        refresh = next(w for w in widgets if isinstance(w, ttk.Button) and w['text'] == '목록 새로고침')
        self.assertFalse(refresh.instate(['disabled']))
        self.root.client.get.side_effect = None
        self.root.client.get.return_value = {'models': []}
        refresh.invoke()
        self.assertEqual(self.root.getvar(str(label['textvariable'])), '설치된 모델이 없습니다.')
        self.root.client.post.assert_not_called()

    def test_closing_window_during_query_is_safe(self):
        callbacks = []
        self.root.job = lambda key, work, done: callbacks.append((work, done))
        App.show_installed_models(self.root)
        window = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
        window.destroy()
        work, done = callbacks[0]
        done(work())


class StartupBrowsingTests(unittest.TestCase):
    def test_browsing_tab_is_default_and_cannot_change_or_load_active_model(self):
        with patch.object(App, 'refresh'), patch.object(App, 'monitor_resources'), \
                patch.object(App, 'start_bridge'), patch.object(App, 'select_model') as select:
            app = App()
            try:
                app.update()
                self.assertEqual(app.model_modes.select(), str(app.inventory_tab))
                self.assertFalse(app.load_model_button.winfo_ismapped())
                current = app.selected.get()
                app.client = Mock()
                app.client.get.return_value = {'models': [{'name': 'a:1b'}, {'name': 'b:4b'}]}
                app.job = lambda key, work, done: done(work())
                app.refresh_installed_inventory()
                app.inventory_models.current(1)
                app.inventory_models.event_generate('<<ComboboxSelected>>')
                app.update()
                self.assertEqual(app.inventory_selected.get(), 'b:4b')
                self.assertEqual(app.selected.get(), current)
                self.assertIsNone(app.model_loading)
                select.assert_not_called()
                app.client.get.assert_called_once_with('/api/tags')
                app.client.post.assert_not_called()
                app.management_toggle.invoke()
                app.update()
                self.assertTrue(app.inventory_models.winfo_ismapped())
                app.model_modes.select(app.model_load_tab)
                app.update()
                self.assertTrue(app.load_model_button.winfo_ismapped())
                self.assertTrue(app.model_loading_bar.winfo_ismapped())
            finally:
                app.closed = True
                app.monitor_stop.set()
                for callback in app.tk.call('after', 'info'):
                    app.after_cancel(callback)
                app.destroy()

    def test_startup_does_not_schedule_automatic_model_load(self):
        with patch.object(App, 'refresh'), patch.object(App, 'monitor_resources'), \
                patch.object(App, 'start_bridge'), patch.object(App, 'load_startup_model') as preload:
            app = App()
            try:
                self.assertFalse(app.startup_model_pending)
                app.after(350, app.quit)
                app.mainloop()
                preload.assert_not_called()
            finally:
                app.closed = True
                app.monitor_stop.set()
                app.destroy()


if __name__ == '__main__':
    unittest.main()
