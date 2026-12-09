import io
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from app import App
from core import fetch_tag_models, search_catalog


FIXTURE = Path(__file__).parent / 'fixtures' / 'gemma4-tags.html'


class CatalogVariantsTests(unittest.TestCase):
    def rows(self):
        with patch('core.open_url', return_value=io.BytesIO(FIXTURE.read_bytes())):
            return fetch_tag_models('gemma4')

    def test_all_official_variants_and_metadata(self):
        rows = self.rows()
        self.assertEqual(len(rows), 51)
        models = dict(rows)
        for tag in ('latest', 'e2b', 'e4b', '12b', '26b', '31b',
                    'e2b-mlx', 'e4b-mlx', '12b-mlx', '26b-mlx', '31b-mlx',
                    'cloud', '31b-cloud'):
            self.assertIn('gemma4:' + tag, models)
        self.assertIn('7.7GB - 8.0GB', models['gemma4:12b'])
        self.assertIn('256K', models['gemma4:12b'])
        self.assertIn('Text, Image', models['gemma4:12b'])

    def test_exact_family_expands_and_tag_query_filters(self):
        rows = self.rows()
        with patch('core.search_models', return_value=[('gemma4', 'Family')]), \
                patch('core.fetch_tag_models', return_value=rows):
            self.assertEqual(search_catalog('gemma4'), rows)
            filtered = search_catalog('gemma4:12b')
            self.assertGreater(len(filtered), 1)
            self.assertTrue(all(name.startswith('gemma4:12b') for name, _ in filtered))

    def test_broad_search_does_not_fetch_every_family(self):
        rows = [('gemma4', 'Family'), ('gemma3', 'Family')]
        with patch('core.search_models', return_value=rows), patch('core.fetch_tag_models') as fetch:
            self.assertEqual(search_catalog('gemma'), rows)
            fetch.assert_not_called()

    def test_empty_tags_reports_failure(self):
        with patch('core.open_url', return_value=io.BytesIO(b'<html>changed</html>')):
            with self.assertRaises(RuntimeError):
                fetch_tag_models('gemma4')

    def test_install_preserves_exact_tag_and_family_opens_variants(self):
        app = Mock(engine='ollama')
        for tag in ('12b', '26b', 'e2b-mlx', '31b-cloud'):
            app.selected_catalog_result.return_value = ('gemma4:' + tag, 'FIT', 'Info')
            App.install_catalog_model(app)
            self.assertEqual(app.target.set.call_args.args, ('gemma4:' + tag,))
        self.assertEqual(app.pull.call_count, 4)
        app.selected_catalog_result.return_value = ('gemma4', 'Unknown', 'Family')
        App.install_catalog_model(app)
        app.load_catalog_tags.assert_called_once_with('gemma4')
        self.assertEqual(app.pull.call_count, 4)

    def test_real_widgets_buttons_scroll_and_install_payload(self):
        rows = self.rows()
        capacity = dict(cpu_threads=16, ram_available_gb=32, ram_total_gb=64,
                        vram_free_gb=8, vram_total_gb=8, gpu_name='Test GPU')
        with patch.object(App, 'refresh'), patch.object(App, 'monitor_resources'), \
                patch.object(App, 'start_bridge'), patch.object(App, 'load_startup_model'), \
                patch('app.hardware_capacity', return_value=capacity):
            app = App()
            try:
                app.geometry('1800x1400')
                app.engine = 'ollama'
                app.notebook.select(app.catalog_tab)
                app.show_results(rows)
                app.update()
                app.refresh_catalog_buttons()
                children = app.results.get_children()
                self.assertEqual(len(children), 51)
                item = next(i for i in children if app.results.item(i, 'values')[0] == 'gemma4:12b')
                app.results.see(item)
                app.update()
                app.refresh_catalog_buttons()
                app.online = True
                app.client = Mock()
                app.client.stream.return_value = iter([{'status': 'success'}])
                app.client.get.return_value = {'models': [{'name': 'gemma4:12b'}]}
                app.job = lambda key, work, done=None, **kw: work()
                app.catalog_buttons[item].invoke()
                app.client.stream.assert_called_once_with(
                    '/api/pull', {'model': 'gemma4:12b', 'stream': True}, app.cancel)
                self.assertEqual(app.target.get(), 'gemma4:12b')
                app.results.see(children[-1])
                app.update()
                app.refresh_catalog_buttons()
                self.assertIn(children[-1], app.catalog_buttons)
                app.update_idletasks()
                for row, button in app.catalog_buttons.items():
                    self.assertTrue(app.results.bbox(row, 'install'))
                    self.assertTrue(button.winfo_ismapped())
                app.show_results([('gemma4', 'Family')])
                app.update()
                app.refresh_catalog_buttons()
                self.assertEqual(len(app.catalog_buttons), 1)
                self.assertEqual(next(iter(app.catalog_buttons.values())).cget('text'), '태그 보기')
                # Return to the same family results without automatically
                # reopening tags from the restored Treeview selection event.
                families = [('model' + str(i), 'Family') for i in range(40)]
                families.append(('gemma4', 'Gemma family'))
                app.query.set('gemma')
                app.show_results(families)
                parent_item = app.results.get_children()[-1]
                app.results.see(parent_item)
                app.update()
                app.refresh_catalog_buttons()
                scroll = app.results.yview()[0]
                app.job = lambda key, work, done=None, **kw: done(work()) if done else work()
                with patch('app.fetch_tag_models', return_value=rows) as fetch:
                    app.catalog_buttons[parent_item].invoke()
                    app.update()
                    self.assertEqual(len(app.results.get_children()), 51)
                    self.assertFalse(app.catalog_back_button.instate(['disabled']))
                    app.catalog_back_button.invoke()
                    app.update()
                    self.assertEqual(fetch.call_count, 1)
                    restored = [app.results.item(i, 'values')[0] for i in app.results.get_children()]
                    self.assertEqual(restored, [name for name, _ in families])
                    self.assertEqual(app.query.get(), 'gemma')
                    self.assertEqual(app.results.item(app.results.selection()[0], 'values')[0], 'gemma4')
                    self.assertAlmostEqual(app.results.yview()[0], scroll)
                    self.assertTrue(app.catalog_back_button.instate(['disabled']))
                # Direct exact searches still have an unexpanded family parent.
                app.query.set('gemma4:12b')
                app.show_results(rows)
                with patch('app.search_models', return_value=[('gemma4', 'Family')]) as search:
                    app.catalog_back_button.invoke()
                    app.update()
                    search.assert_called_once_with('gemma4')
                    self.assertEqual(app.query.get(), 'gemma4')
                    self.assertEqual(len(app.results.get_children()), 1)
                    self.assertTrue(app.catalog_back_button.instate(['disabled']))
                # A late tag response must not replace the parent after Back.
                app.catalog_parent = dict(rows=families, query='gemma', selected='gemma4',
                                          scroll=0, target='', tags=('latest',), tag='latest')
                app.show_results(rows)
                pending = []
                app.job = lambda key, work, done=None, **kw: pending.append(done)
                app.load_catalog_tags('gemma4')
                app.catalog_back_button.invoke()
                pending[0](rows)
                app.update()
                self.assertEqual(len(app.results.get_children()), len(families))
            finally:
                app.closed = True
                app.monitor_stop.set()
                for callback in app.tk.call('after', 'info'):
                    app.after_cancel(callback)
                app.destroy()
