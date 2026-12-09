import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

from app import App


class InventoryConnectionTests(unittest.TestCase):
    def make_app(self, engine='ollama'):
        app = Mock()
        app.client.engine = engine
        app.busy = set()
        app.client.get.side_effect = [
            URLError(ConnectionRefusedError(10061, 'refused')),
            {'models': [{'name': 'installed:1b'}]},
        ]
        return app

    def test_offline_ollama_starts_server_and_retries_without_loading(self):
        app = self.make_app()
        with patch('app.find_ollama', return_value='ollama.exe'):
            models = App.installed_models_with_connection(app, app.client, {'keep_alive': '30m'})
        self.assertEqual(models, [{'name': 'installed:1b'}])
        app.start_server_worker.assert_called_once_with('ollama.exe', {'keep_alive': '30m'})
        app.client.post.assert_not_called()
        app.select_model.assert_not_called()
        app.load_model.assert_not_called()

    def test_lemonade_connection_never_preloads_flm(self):
        app = self.make_app('lemonade')
        with patch('app.find_lemonade', return_value='LemonadeServer.exe'):
            App.installed_models_with_connection(app, app.client, {})
        app.start_npu_server_worker.assert_called_once_with('LemonadeServer.exe', {}, prepare_model=False)
        app.client.post.assert_not_called()

    def test_online_query_does_not_start_server(self):
        app = self.make_app()
        app.client.get.side_effect = None
        app.client.get.return_value = {'models': []}
        self.assertEqual(App.installed_models_with_connection(app, app.client, {}), [])
        app.start_server_worker.assert_not_called()

    def test_non_connection_error_does_not_start_server(self):
        app = self.make_app()
        app.client.get.side_effect = URLError(TimeoutError('timeout'))
        with self.assertRaises(URLError):
            App.installed_models_with_connection(app, app.client, {})
        app.start_server_worker.assert_not_called()

    def test_missing_engine_explains_installation_without_download(self):
        app = self.make_app()
        with patch('app.find_ollama', return_value=None), self.assertRaisesRegex(RuntimeError, '설치'):
            App.installed_models_with_connection(app, app.client, {})
        app.start_server_worker.assert_not_called()

    def test_existing_start_job_does_not_spawn_another_server(self):
        app = self.make_app()
        app.busy = {'server'}
        with self.assertRaisesRegex(RuntimeError, '연결 작업 중'):
            App.installed_models_with_connection(app, app.client, {})
        app.start_server_worker.assert_not_called()
