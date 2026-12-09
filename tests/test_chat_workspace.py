import base64
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from app import App
from chat_workspace import ChatStore, DesktopChat, markdown_parser, math_png
from response_clipboard import html_clipboard_payload, response_formats


class ChatStoreTests(unittest.TestCase):
    def test_export_keeps_markdown_and_attachments_portable(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ChatStore(Path(directory) / 'history')
            session = DesktopChat.empty_session()
            image = store.attach(session['id'], image=Image.new('RGB', (8, 8), 'blue'))
            session.update(title='한글 대화', messages=[
                dict(role='user', content='이미지 질문', attachments=[image]),
                dict(role='assistant', content='**답변**\n\n$x^2$', thinking='추론')])
            destination = Path(directory) / '한글 내보내기.md'
            store.export(session, destination)
            source = destination.read_text('utf-8')
            self.assertIn('**답변**\n\n$x^2$', source)
            self.assertIn('추론', source)
            copied = destination.parent / image['path']
            self.assertEqual(copied.read_bytes(), store.attachment_path(image['path']).read_bytes())
            # Export metadata remains usable for continuing a conversation.
            restored_path = destination.with_name(session['id'] + '.md')
            destination.rename(restored_path)
            restored = ChatStore(directory).load(session['id'])
            self.assertEqual(restored['messages'], session['messages'])
            self.assertEqual(session['updated'], '')

    def test_render_copy_html_and_unicode_offsets(self):
        fragment, plain = response_formats('# 한글\n\n| 구분 | 설명 |\n| :--- | ---: |\n| **부모** | $x^2$ |', markdown_parser())
        self.assertIn('<table style=', fragment)
        self.assertIn('<strong>부모</strong>', fragment)
        self.assertIn('text-align:right', fragment)
        self.assertIn('부모\tx^2', plain)
        self.assertNotIn('**', plain)
        payload = html_clipboard_payload(fragment)
        import re
        offsets = {key.decode(): int(value) for key, value in re.findall(rb'(StartHTML|EndHTML|StartFragment|EndFragment):(\d+)', payload)}
        self.assertEqual(payload[offsets['StartFragment']:offsets['EndFragment']].decode('utf-8'), fragment)
        self.assertTrue(payload[offsets['StartHTML']:offsets['EndHTML']].endswith(b'</html>'))

    def test_markdown_roundtrip_and_real_image_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ChatStore(directory)
            session = DesktopChat.empty_session()
            image = store.attach(session['id'], image=Image.new('RGB', (30, 20), 'blue'))
            file = Path(directory) / 'sample.md'
            file.write_text('# 참고 자료\n한글 **중요**', encoding='utf-8')
            document = store.attach(session['id'], path=file)
            session.update(title='한글 대화', model='vision-test', messages=[dict(role='user', content='분석', attachments=[image, document]), dict(role='assistant', content='답변', thinking='추론')])
            store.save(session)
            source = store.path(session['id']).read_text('utf-8')
            self.assertIn('## 나', source)
            self.assertIn('![붙여넣은 이미지.png]', source)
            self.assertIn('답변', source)
            restored = store.load(session['id'])
            self.assertEqual(restored, session)
            request = store.api_messages(restored['messages'])
            self.assertTrue(base64.b64decode(request[0]['images'][0]).startswith(b'\x89PNG'))
            self.assertIn('# 참고 자료', request[0]['content'])
            self.assertNotIn('thinking', request[1])
            self.assertNotIn('attachments', request[0])
            with self.assertRaises(ValueError):
                store.path('../escape')
            with self.assertRaises(ValueError):
                store.attachment_path('../escape.png')

    def test_markdown_extensions_preserve_code_and_punctuation(self):
        source = r'''# 제목
**결론(p < .05)!**입니다. **[a_b + c/d]**
$x^2$ 그리고 \(\alpha+\beta\), /[\frac{1}{2}/], /(a+b/)

$$
\sum_{i=1}^{n} x_i
$$

```
**literal** $not_math$
```
'''
        tokens = markdown_parser().parse(source)
        inline = [child for token in tokens for child in (token.children or [])]
        self.assertEqual(sum(t.type == 'strong_open' for t in inline), 2)
        self.assertEqual(sum(t.type == 'math' for t in inline), 4)
        self.assertEqual(sum(t.type == 'math_block' for t in tokens), 1)
        self.assertIn('**literal** $not_math$', next(t.content for t in tokens if t.type == 'fence'))


class ChatWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for patcher in (patch('app.DATA', Path(self.temp.name)), patch.object(App, 'refresh'), patch.object(App, 'monitor_resources'), patch.object(App, 'start_bridge'), patch.object(App, 'load_startup_model')):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = App()
        self.addCleanup(self.close)
        self.app.notebook.select(self.app.chat_page)
        self.app.selected.set('vision-test')
        self.app.online = True
        self.app.update()
        self.chat = self.app.desktop_chat

    def test_settings_panel_leaves_room_for_messages(self):
        self.app.geometry('1380x780')
        self.app.update()
        self.assertGreater(self.app.transcript.winfo_width(), 450)
        self.assertGreater(self.app.prompt.winfo_height(), 40)
        self.assertGreater(self.app.chat_view.system.winfo_height(), 20)
        png = Image.open(__import__('io').BytesIO(math_png(r'\frac{1}{n}\sum_{i=1}^{n} x_i', '#e5e7eb')))
        self.assertEqual(png.mode, 'RGBA')
        self.assertEqual(png.getpixel((0, 0))[3], 0, 'math must stay readable on a dark preview')
        with patch.object(self.app, 'search'):
            self.app.notebook.select(self.app.catalog_tab)
            self.app.update()
        self.assertTrue(self.app.manager_details.winfo_ismapped())
        self.app.toggle_management_panel()
        self.app.update()
        self.assertFalse(self.app.manager_details.winfo_ismapped())

    def test_preview_table_cells_wrap_and_cleanup(self):
        self.app.geometry('1380x780')
        source = '| 구분 | 부모 코치 | 육아 전문가 | 심리 상담가 |\n| --- | :--- | :---: | ---: |\n| 주요 목적 | **스스로 해결할 힘을 찾도록 돕는 것** (성장) | 올바른 방법론과 지식을 전달하는 것 (정보) | 과거의 문제를 이해하고 치유하는 것 (치유) |\n| 역할 | 파트너 | 지식 전달자 | 치료자 |'
        self.chat.session['messages'] = [dict(role='assistant', content=source)]
        self.chat.render()
        self.app.update()
        preview = self.app.chat_view.preview
        self.assertEqual(len(preview.tables), 1)
        frame, rows = preview.tables[0]
        self.assertEqual([len(row) for row in rows], [4, 4, 4])
        self.assertEqual(rows[1][1].get('1.0', 'end-1c'), '스스로 해결할 힘을 찾도록 돕는 것 (성장)')
        self.assertTrue(rows[1][1].tag_ranges('style_bold'))
        self.assertEqual(rows[0][3].tag_cget('align', 'justify'), 'right')
        self.assertGreater(int(rows[1][1].cget('height')), 1)
        self.assertLessEqual(int(rows[0][0].cget('height')), 3)
        self.assertLessEqual(int(rows[1][1].cget('height')), 8)
        self.app.geometry('1100x780')
        self.app.update()
        self.assertLess(frame.winfo_width(), preview.winfo_width())
        self.chat.render()
        self.app.update()
        self.assertFalse(frame.winfo_exists())
        self.assertEqual(len(preview.tables), 1)

    def test_save_markdown_button_exports_and_reports_result(self):
        self.chat.session.update(title='한글:질문?', messages=[
            dict(role='user', content='질문'), dict(role='assistant', content='**답변**')])
        destination = Path(self.temp.name) / '사용자 저장.md'
        with patch('chat_workspace.filedialog.asksaveasfilename', return_value=str(destination)) as dialog, \
                patch('chat_workspace.messagebox.showinfo') as info:
            self.app.chat_view.save_markdown_button.invoke()
        self.assertEqual(dialog.call_args.kwargs['initialfile'], '한글_질문_.md')
        self.assertIn('**답변**', destination.read_text('utf-8'))
        self.assertIn(str(destination), info.call_args.args[1])

    def test_save_markdown_cancel_empty_and_write_failure(self):
        with patch('chat_workspace.filedialog.asksaveasfilename') as dialog, \
                patch('chat_workspace.messagebox.showinfo') as info:
            self.app.chat_view.save_markdown_button.invoke()
            dialog.assert_not_called()
            info.assert_called_once()
        self.chat.session['messages'] = [dict(role='user', content='질문')]
        with patch('chat_workspace.filedialog.asksaveasfilename', return_value=''), \
                patch.object(self.chat.store, 'export') as export:
            self.app.chat_view.save_markdown_button.invoke()
            export.assert_not_called()
        with patch('chat_workspace.filedialog.asksaveasfilename', return_value='export.md'), \
                patch.object(self.chat.store, 'export', side_effect=PermissionError('접근 거부')), \
                patch('chat_workspace.messagebox.showerror') as error, \
                patch('chat_workspace.messagebox.showinfo') as info:
            self.app.chat_view.save_markdown_button.invoke()
            error.assert_called_once()
            info.assert_not_called()

    def test_response_copy_buttons_use_latest_answer(self):
        answer = '# 응답\n\n**강조**'
        self.chat.session['messages'] = [dict(role='user', content='질문'), dict(role='assistant', content='이전 답변'),
                                         dict(role='assistant', content=answer), dict(role='user', content='다음 질문')]
        self.app.chat_view.copy_markdown_button.invoke()
        self.app.update()
        self.assertEqual(self.app.clipboard_get(), answer)
        with patch('response_clipboard.copy_rendered') as copy:
            self.app.chat_view.copy_render_button.invoke()
            self.assertEqual(copy.call_args.args[1], answer)

    def test_question_buttons_copy_edit_delete_and_persist(self):
        attachment = self.chat.store.attach(self.chat.session['id'], image=Image.new('RGB', (20, 20), 'blue'))
        question = dict(role='user', content='원래 질문\n두 번째 줄', attachments=[attachment])
        answer = dict(role='assistant', content='기존 답변')
        self.chat.session['messages'] = [question, answer]
        view = self.app.chat_view
        self.chat.render()
        self.app.update()
        frame = view.preview.question_frames[0]
        buttons = frame.winfo_children()
        self.assertEqual([button.cget('text') for button in buttons], ['질문복사', '다시질문', '질문편집', '질문지우기'])
        buttons[0].invoke()
        self.assertEqual(self.app.clipboard_get(), question['content'])
        buttons[2].invoke()
        self.assertEqual(view.prompt.get('1.0', 'end-1c'), question['content'])
        self.assertEqual(self.chat.draft, question['content'])
        self.assertEqual(self.chat.attachments, [attachment])
        self.assertEqual(self.chat.session['messages'], [question, answer])
        self.chat.render()
        self.assertFalse(frame.winfo_exists())
        view.tabs.select(1)
        self.app.update()
        view.source_question_frames[0].winfo_children()[3].invoke()
        self.assertEqual(self.chat.session['messages'], [answer])
        self.assertEqual(self.chat.store.load(self.chat.session['id'])['messages'], [answer])
        self.assertEqual(self.app.history, [answer])

    def test_question_resend_uses_selected_text_and_attachments(self):
        attachment = self.chat.store.attach(self.chat.session['id'], image=Image.new('RGB', (20, 20), 'red'))
        question = dict(role='user', content='사진을 설명해 줘', attachments=[attachment])
        self.chat.session['messages'] = [question, dict(role='assistant', content='이전 답변'),
                                         dict(role='user', content='다른 질문'), dict(role='assistant', content='다른 답변')]
        self.app.client = Mock()
        self.app.client.stream.return_value = iter([{'message': {'content': '새 답변'}, 'done': True}])
        self.chat.render()
        self.app.chat_view.preview.question_frames[0].winfo_children()[1].invoke()
        self.assertTrue(self.chat.generating)
        self.assertEqual(str(self.app.chat_view.preview.question_frames[0].winfo_children()[2].cget('state')), 'disabled')
        self.chat.question_action(0, 'delete', self.app.chat_view)
        self.assertEqual(len(self.chat.session['messages']), 6)
        self.finish()
        request = self.app.client.stream.call_args.args[1]
        self.assertEqual(request['messages'][-1]['content'], question['content'])
        self.assertTrue(request['messages'][-1]['images'])
        self.assertEqual(self.chat.session['messages'][-2], question)
        self.assertEqual(self.chat.session['messages'][-1]['content'], '새 답변')

    def close(self):
        self.app.closed = True
        self.app.monitor_stop.set()
        self.app.update_idletasks()
        for callback in self.app.tk.call('after', 'info'):
            self.app.after_cancel(callback)
        self.app.destroy()

    def finish(self):
        deadline = time.monotonic() + 8
        while self.chat.generating and time.monotonic() < deadline:
            self.app.update()
            time.sleep(.01)
        self.app.update()
        self.assertFalse(self.chat.generating)

    def test_stream_thinking_metrics_attachments_save_and_restore(self):
        self.chat.attach(image=Image.new('RGB', (20, 20), 'red'))
        self.app.prompt.insert('1.0', '이 이미지를 설명해 줘')
        self.chat.settings['num_predict'].set('1200')
        self.chat.settings['think'].set('off')
        self.app.client = Mock()
        self.app.client.stream.return_value = iter([
            {'message': {'thinking': '이미지를 확인합니다.'}},
            {'message': {'content': '# 결과\n**빨간색(RGB)!**입니다. $x^2$'}},
            {'message': {}, 'done': True, 'prompt_eval_count': 18, 'eval_count': 24, 'eval_duration': 2000000000}])
        self.app.prompt.event_generate('<Control-Return>')
        # Direct Tk event dispatch needs a focused widget on Windows.
        if not self.chat.generating:
            self.app.send()
        self.finish()
        request = self.app.client.stream.call_args.args[1]
        self.assertTrue(request['messages'][0]['images'])
        self.assertEqual(request['options']['num_predict'], 1200)
        self.assertIs(request['think'], False)
        self.assertIn('총 생성 24', self.chat.stats.get())
        self.assertIn('12.0 token/s', self.chat.stats.get())
        self.assertIn('이미지를 확인', self.chat.session['messages'][-1]['thinking'])
        self.assertTrue(self.app.transcript.images, 'math and attachment must render')
        self.assertFalse(self.app.transcript.math_errors)
        session_id = self.chat.session['id']
        self.chat.new()
        self.chat.load(session_id)
        self.assertEqual(len(self.chat.session['messages']), 2)
        self.assertTrue(self.app.history[0]['images'])

    def test_fullscreen_tabs_share_draft_and_return(self):
        self.app.prompt.insert('1.0', '입력 유지')
        self.app.chat_view.sync_draft()
        self.chat.fullscreen()
        self.app.update()
        self.assertEqual(len(self.app.workspace_tabs.tabs()), 2)
        self.assertEqual(self.app.workspace_tabs.tab(0, 'text'), '전체 페이지')
        self.assertEqual(self.app.full_chat_view.prompt.get('1.0', 'end-1c'), '입력 유지')
        self.assertGreater(self.app.full_chat_view.preview.winfo_height(), 200)
        self.chat.exit_fullscreen()
        self.app.update()
        self.assertFalse(self.app.attributes('-fullscreen'))
        self.assertEqual(self.app.workspace_tabs.index(self.app.workspace_tabs.select()), 0)

    def test_chat_controls_preserve_draft_and_preview_images(self):
        view = self.app.chat_view
        self.app.prompt.insert('1.0', '유지할 질문')
        view.sync_draft()
        width = view.preview.winfo_width()
        view.settings_button.invoke()
        self.app.update()
        self.assertFalse(view.settings_panel.winfo_ismapped())
        self.assertGreater(view.preview.winfo_width(), width)
        view.theme_button.invoke()
        self.assertEqual(self.app.ui_theme, 'light')
        self.assertEqual(view.prompt.cget('background'), '#ffffff')
        self.assertEqual(view.attachments_list.cget('background'), '#ffffff')
        self.chat.attach(image=Image.new('RGB', (320, 200), 'blue'))
        self.app.update()
        self.assertEqual(len(view.attachment_photos), 1)
        thumbnail = view.attachment_thumbnails.winfo_children()[0]
        thumbnail.invoke()
        self.app.update()
        windows = [w for w in self.app.winfo_children() if w.winfo_class() == 'Toplevel']
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].title(), self.chat.attachments[0]['name'])
        windows[0].destroy()
        self.chat.session['messages'] = [dict(role='user', content='사진', attachments=list(self.chat.attachments))]
        self.chat.render()
        self.assertTrue(any(t.startswith('attachment_') for t in view.preview.tag_names()))
        self.chat.fullscreen()
        self.app.update()
        full = self.app.full_chat_view
        self.assertEqual(full.prompt.get('1.0', 'end-1c'), '유지할 질문')
        self.assertFalse(full.settings_panel.winfo_ismapped())
        self.assertIn('복귀', full.fullscreen_button.cget('text'))
        full.fullscreen_button.invoke()
        self.app.update()
        self.assertFalse(self.chat.is_fullscreen)
        self.assertEqual(view.prompt.get('1.0', 'end-1c'), '유지할 질문')
        view.settings_button.invoke()
        view.theme_button.invoke()
        self.app.update()
        self.assertTrue(view.settings_panel.winfo_ismapped())
        self.assertEqual(self.app.ui_theme, 'dark')

    @unittest.skipUnless(__import__('os').name == 'nt', 'Windows monitor placement')
    def test_fullscreen_uses_each_connected_monitor_and_restores_position(self):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                          ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        bounds = []
        callback = callback_type(lambda m, d, r, p: bounds.append(
            (r.contents.left, r.contents.top, r.contents.right, r.contents.bottom)) or True)
        user32.EnumDisplayMonitors(None, None, callback, 0)
        def window_rect():
            rect = wintypes.RECT()
            user32.GetWindowRect(user32.GetAncestor(self.app.winfo_id(), 2), ctypes.byref(rect))
            return (rect.left, rect.top, rect.right, rect.bottom)
        for left, top, right, bottom in bounds:
            with self.subTest(monitor=(left, top, right, bottom)):
                self.app.state('normal')
                self.app.update()
                hwnd = user32.GetAncestor(self.app.winfo_id(), 2)
                user32.SetWindowPos(hwnd, None, left + 70, top + 60, 1380, 780, 0x0040)
                self.app.update()
                before = window_rect()
                self.chat.fullscreen()
                self.app.update()
                self.assertEqual(window_rect(), (left, top, right, bottom))
                self.chat.exit_fullscreen()
                self.app.update()
                self.assertEqual(window_rect(), before)
                self.app.state('zoomed')
                self.app.update()
                before_zoomed = window_rect()
                self.chat.fullscreen()
                self.app.update()
                self.assertEqual(window_rect(), (left, top, right, bottom))
                self.chat.exit_fullscreen()
                self.app.update()
                self.assertEqual(self.app.state(), 'zoomed')
                self.assertEqual(window_rect(), before_zoomed)

    def test_partial_error_saved_and_send_restored(self):
        def stream(*_):
            yield {'message': {'content': '부분 답변'}}
            raise RuntimeError('test connection failed')
        self.app.client = Mock()
        self.app.client.stream.side_effect = stream
        self.app.prompt.insert('1.0', '오류 테스트')
        self.app.send()
        self.finish()
        last = self.chat.session['messages'][-1]
        self.assertEqual(last['content'], '부분 답변')
        self.assertIn('test connection failed', last['error'])
        self.assertEqual(str(self.app.send_button.cget('state')), 'normal')
        self.assertEqual(self.chat.store.load(self.chat.session['id'])['messages'][-1], last)

    def test_clipboard_image_and_text_paste(self):
        with patch('chat_workspace.ImageGrab.grabclipboard', return_value=Image.new('RGB', (8, 8))):
            self.assertEqual(self.app.chat_view.clipboard_paste(), 'break')
        self.assertEqual(self.chat.attachments[0]['kind'], 'image')
        with patch('chat_workspace.ImageGrab.grabclipboard', return_value=None):
            self.assertIsNone(self.app.chat_view.clipboard_paste())

    def test_cancel_keeps_partial_and_blocks_overlap(self):
        def stream(*_):
            yield {'message': {'content': '중간'}}
            self.chat.cancel.set()
            yield {'message': {'content': '무시'}}
        self.app.client = Mock()
        self.app.client.stream.side_effect = stream
        self.app.prompt.insert('1.0', '중지 테스트')
        self.app.send()
        self.app.send()
        self.finish()
        self.assertEqual(self.app.client.stream.call_count, 1)
        self.assertEqual(self.chat.session['messages'][-1]['content'], '중간')
        self.assertIn('중지', self.chat.session['messages'][-1]['error'])


if __name__ == '__main__':
    unittest.main()
