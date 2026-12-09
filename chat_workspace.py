"""Local desktop chat workspace, Markdown preview and portable Markdown history."""
import base64
import copy
import io
import json
import os
import re
import shutil
import time
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from tkinter import font as tkfont

from markdown_it import MarkdownIt
from PIL import Image, ImageGrab, ImageOps, ImageTk

from core import chat_performance, effective_performance


DELIMITERS = [('$$', '$$'), (r'\[', r'\]'), (r'\(', r'\)'), ('/[', '/]'), ('/(', '/)'), ('$', '$')]

PREVIEW_COLORS = {
    'light': dict(body='#233047', h1='#1d4ed8', h2='#6d28d9', h3='#0f766e',
                  h4='#b45309', h5='#be185d', h6='#475569', bold='#9d174d',
                  italic='#047857', link='#1d4ed8', quote='#6d28d9',
                  code='#0e7490', code_bg='#eaf2f8', marker='#7c3aed', role='#0369a1', error='#b91c1c'),
    'dark': dict(body='#e5e7eb', h1='#93c5fd', h2='#c4b5fd', h3='#5eead4',
                 h4='#fcd34d', h5='#f9a8d4', h6='#cbd5e1', bold='#f9a8d4',
                 italic='#6ee7b7', link='#93c5fd', quote='#c4b5fd',
                 code='#67e8f9', code_bg='#1e293b', marker='#c4b5fd', role='#7dd3fc', error='#fca5a5'),
}


def math_inline(state, silent):
    for opening, closing in DELIMITERS:
        if not state.src.startswith(opening, state.pos):
            continue
        end = state.src.find(closing, state.pos + len(opening))
        while end >= 0 and state.src[end - 1:end] == '\\':
            end = state.src.find(closing, end + len(closing))
        if end < 0:
            return False
        content = state.src[state.pos + len(opening):end].strip()
        if not content:
            return False
        if not silent:
            token = state.push('math', '', 0)
            token.content = content
            token.meta = {'display': opening in ('$$', r'\[', '/[')}
        state.pos = end + len(closing)
        return True
    return False


def slash_text(state, silent):
    # CommonMark's text scanner otherwise swallows forward-slash delimiters.
    if state.src.startswith(('/[', '/('), state.pos):
        if math_inline(state, silent):
            return True
    terminator = state.md.inline.terminator_re.search(state.src, state.pos)
    end = terminator.start() if terminator else state.posMax
    for opening in ('/[', '/('):
        candidate = state.src.find(opening, state.pos)
        if candidate >= 0:
            end = min(end, candidate)
    if end == state.pos:
        return False
    if not silent:
        state.pending += state.src[state.pos:end]
    state.pos = end
    return True


def relaxed_strong(state, silent):
    # AI answers often put punctuation against the closing ** delimiter.
    if not state.src.startswith('**', state.pos):
        return False
    end = state.src.find('**', state.pos + 2)
    if end <= state.pos + 2:
        return False
    if not silent:
        state.push('strong_open', 'strong', 1)
        state.md.inline.parse(state.src[state.pos + 2:end], state.md, state.env, state.tokens)
        state.push('strong_close', 'strong', -1)
    state.pos = end + 2
    return True


def math_block(state, start, end, silent):
    pos = state.bMarks[start] + state.tShift[start]
    first = state.src[pos:state.eMarks[start]]
    for opening, closing in DELIMITERS[:3] + [('/[', '/]')]:
        if opening == r'\(' or not first.startswith(opening):
            continue
        lines = [first[len(opening):]]
        line = start
        while closing not in lines[-1] and line + 1 < end:
            line += 1
            lines.append(state.src[state.bMarks[line] + state.tShift[line]:state.eMarks[line]])
        if closing not in lines[-1] or lines[-1].split(closing, 1)[1].strip():
            return False
        if silent:
            return True
        lines[-1] = lines[-1].split(closing, 1)[0]
        token = state.push('math_block', '', 0)
        token.content = '\n'.join(lines).strip()
        token.map = [start, line + 1]
        state.line = line + 1
        return True
    return False


def markdown_parser():
    parser = MarkdownIt('commonmark', {'html': False}).enable('table').enable('strikethrough')
    parser.inline.ruler.before('escape', 'chat_math', math_inline)
    parser.inline.ruler.at('text', slash_text)
    parser.inline.ruler.before('emphasis', 'chat_strong', relaxed_strong)
    parser.block.ruler.before('fence', 'chat_math_block', math_block)
    return parser


@lru_cache(maxsize=256)
def math_png(source, color):
    import matplotlib
    from matplotlib.mathtext import math_to_image
    output = io.BytesIO()
    # Mathtext renders locally; no browser, external TeX or remote service.
    with matplotlib.rc_context({'savefig.transparent': True}):
        math_to_image('$' + source.replace('\n', ' ') + '$', output, dpi=135, format='png', color=color)
    return output.getvalue()


def session_markdown(session):
    metadata = base64.b64encode(json.dumps(session, ensure_ascii=False).encode()).decode()
    parts = [f"# {session['title']}\n", f"모델: {session.get('model', '')} · 저장: {session['updated']}\n"]
    for message in session['messages']:
        parts.append('\n## ' + ('나' if message['role'] == 'user' else 'AI') + '\n\n' + message['content'] + '\n')
        for attachment in message.get('attachments', []):
            prefix = '!' if attachment['kind'] == 'image' else ''
            parts.append(f"\n{prefix}[{attachment['name']}]({attachment['path']})\n")
        if message.get('thinking'):
            parts.append('\n<details><summary>추론</summary>\n\n' + message['thinking'] + '\n\n</details>\n')
        if message.get('error'):
            parts.append('\n> ' + message['error'] + '\n')
    parts.append('\n<!-- ollama-desk-session-v1:' + metadata + ' -->\n')
    return '\n'.join(parts)


class ChatStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, session_id):
        if not re.fullmatch(r'[a-f0-9]{32}', session_id):
            raise ValueError('잘못된 대화 ID')
        return self.root / (session_id + '.md')

    def save(self, session):
        session['updated'] = datetime.now().isoformat(timespec='seconds')
        path = self.path(session['id'])
        temporary = path.with_suffix('.tmp')
        temporary.write_text(session_markdown(session), encoding='utf-8')
        os.replace(temporary, path)

    def load(self, session_id):
        source = self.path(session_id).read_text('utf-8')
        match = re.search(r'<!-- ollama-desk-session-v1:([A-Za-z0-9+/=]+) -->', source)
        if not match:
            raise ValueError('대화 메타데이터가 없는 파일입니다.')
        result = json.loads(base64.b64decode(match[1]))
        if result.get('id') != session_id or not isinstance(result.get('messages'), list):
            raise ValueError('손상된 대화 파일입니다.')
        return result

    def export(self, session, destination):
        destination = Path(destination)
        exported = copy.deepcopy(session)
        exported['updated'] = datetime.now().isoformat(timespec='seconds')
        for message in exported['messages']:
            for attachment in message.get('attachments', []):
                source = self.attachment_path(attachment['path'])
                # Keep links portable when the Markdown is saved outside history.
                relative = Path(exported['id']) / source.name
                target = destination.parent / relative
                if source.resolve() != target.resolve():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
                attachment['path'] = relative.as_posix()
        destination.write_text(session_markdown(exported), encoding='utf-8')

    def list(self):
        sessions = []
        for path in self.root.glob('*.md'):
            try:
                session = self.load(path.stem)
                sessions.append((session['updated'], session['id'], session['title']))
            except (OSError, ValueError, KeyError):
                continue
        return sorted(sessions, reverse=True)

    def attachment_path(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError('첨부 파일 경로가 저장 폴더 밖입니다.')
        return path

    def attach(self, session_id, path=None, image=None):
        folder = self.path(session_id).with_suffix('')
        folder.mkdir(exist_ok=True)
        name = Path(path).name if path else '붙여넣은 이미지.png'
        suffix = Path(path).suffix.lower() if path else '.png'
        if path and Path(path).stat().st_size > 20 * 1024 * 1024:
            raise ValueError('파일 한 개는 20MB 이하로 첨부하세요.')
        if image is not None or suffix in ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif'):
            if image is None:
                with Image.open(path) as original:
                    image = ImageOps.exif_transpose(original).copy()
            image = image.convert('RGB')
            image.thumbnail((2048, 2048))
            target = folder / (uuid.uuid4().hex + '.png')
            image.save(target)
            return dict(name=name, kind='image', path=target.relative_to(self.root).as_posix())
        if suffix in ('.txt', '.md', '.csv', '.tsv', '.json', '.py', '.r', '.js', '.html', '.yaml', '.yml', '.log', '.xml', '.tex', '.css'):
            raw = Path(path).read_bytes()
            try:
                text = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = raw.decode('cp949')
        elif suffix == '.pdf':
            import fitz
            with fitz.open(path) as document:
                text = '\n'.join(page.get_text() for page in document)
        elif suffix == '.docx':
            from docx import Document
            document = Document(path)
            text = '\n'.join([p.text for p in document.paragraphs] + ['\t'.join(cell.text for cell in row.cells) for table in document.tables for row in table.rows])
        else:
            raise ValueError('지원 파일: 이미지, 텍스트/Markdown/코드/CSV, PDF, DOCX')
        if not text.strip():
            raise ValueError('읽을 텍스트가 없습니다. 스캔 문서는 이미지로 첨부하세요.')
        if len(text) > 150000:
            raise ValueError('추출된 텍스트가 15만 자를 초과합니다. 파일을 나누어 첨부하세요.')
        target = folder / (uuid.uuid4().hex + suffix)
        target.write_bytes(Path(path).read_bytes())
        return dict(name=name, kind='text', path=target.relative_to(self.root).as_posix(), text=text)

    def api_messages(self, messages):
        result = []
        for message in messages:
            if message.get('error') and not message['content']:
                continue
            item = dict(role=message['role'], content=message['content'])
            images = []
            for attachment in message.get('attachments', []):
                if attachment['kind'] == 'image':
                    images.append(base64.b64encode(self.attachment_path(attachment['path']).read_bytes()).decode())
                else:
                    item['content'] += f"\n\n[첨부 자료: {attachment['name']}]\n{attachment['text']}\n[첨부 자료 끝]"
            if images:
                item['images'] = images
            result.append(item)
        return result


class Preview(ScrolledText):
    def __init__(self, master, cell=False):
        super().__init__(master, height=5, wrap='word', font=('맑은 고딕', 11), padx=14, pady=12, state='disabled')
        self.parser = markdown_parser()
        self.images = []
        self.math_errors = []
        self.tables = []
        if cell:
            self.vbar.pack_forget()
            self.configure(width=1, height=1, padx=8, pady=6, borderwidth=0, highlightthickness=0)
        else:
            self.bind('<Configure>', lambda _: self.resize_tables())
        self.open_image = None
        self.tag_configure('code', font=('Consolas', 11), lmargin1=14, lmargin2=14, spacing1=5, spacing3=5)
        self.tag_configure('quote', lmargin1=18, lmargin2=18)
        self.tag_configure('role', font=('맑은 고딕', 11, 'bold'), spacing1=12, spacing3=8)
        self.tag_configure('error', foreground='#ef6464')
        self.apply_preview_colors()

    def apply_preview_colors(self):
        red, green, blue = self.winfo_rgb(self.cget('background'))
        light = (red * .2126 + green * .7152 + blue * .0722) / 65535 > .5
        self.colors = PREVIEW_COLORS['light' if light else 'dark']
        self.configure(foreground=self.colors['body'])
        self.tag_configure('code', foreground=self.colors['code'], background=self.colors['code_bg'])
        for tag, color in (('quote', 'quote'), ('role', 'role'), ('error', 'error'),
                           ('list_marker', 'marker'), ('rule', 'h6')):
            self.tag_configure(tag, foreground=self.colors[color])

    def resize_tables(self):
        for frame, rows in self.tables:
            columns = max(map(len, rows), default=1)
            unit = max(1, tkfont.Font(font=self.cget('font')).measure('0'))
            width = max(1, (self.winfo_width() - 40 - columns * 20) // (columns * unit))
            for row in rows:
                for cell in row:
                    cell.configure(width=width)
            frame.after_idle(lambda rows=rows: self.fit_table_rows(rows))

    @staticmethod
    def fit_table_rows(rows):
        for row in rows:
            if not row or not row[0].winfo_exists():
                continue
            height = max((cell.count('1.0', 'end', 'displaylines') or (1,))[0] for cell in row)
            for cell in row:
                cell.configure(height=max(1, height))

    def write_table(self, tokens):
        frame = tk.Frame(self, background='#64748b', padx=1, pady=1)
        rows = []
        row = []
        cell = None
        header = False
        for token in tokens:
            if token.type == 'tr_open':
                row = []
                rows.append(row)
            elif token.type in ('th_open', 'td_open'):
                header = token.type == 'th_open'
                cell = Preview(frame, cell=True)
                cell.configure(background=self.cget('background'), foreground=self.cget('foreground'))
                cell.apply_preview_colors()
                alignment = (token.attrGet('style') or '').removeprefix('text-align:')
                cell.tag_configure('align', justify=alignment if alignment in ('left', 'center', 'right') else 'left')
                cell.configure(state='normal')
                cell.frame.grid(row=len(rows) - 1, column=len(row), sticky='nsew', padx=1, pady=1)
                row.append(cell)
                cell.bind('<Configure>', lambda event, row=row: event.widget.after_idle(lambda: self.fit_table_rows([row])))
            elif token.type == 'inline' and cell is not None:
                cell.inline(token.children or [], ('bold',) if header else ())
            elif token.type in ('th_close', 'td_close'):
                cell.tag_add('align', '1.0', 'end')
                cell.configure(state='disabled')
        self.tables.append((frame, rows))
        self.window_create('end', window=frame, padx=0, pady=6)
        self.insert('end', '\n\n')
        self.resize_tables()

    def write_math(self, source, display=False, tags=()):
        if display:
            self.insert('end', '\n')
        try:
            color = self.cget('foreground')
            picture = Image.open(io.BytesIO(math_png(source, color)))
            picture.thumbnail((1000, 220))
            image = ImageTk.PhotoImage(picture, master=self)
            self.images.append(image)
            self.image_create('end', image=image, padx=3, pady=4, align='center')
        except Exception:
            self.math_errors.append(source)
            self.insert('end', '[수식] ' + source, tags)
        if display:
            self.insert('end', '\n')

    def inline(self, tokens, styles=()):
        stack = list(styles)
        for token in tokens:
            if token.type in ('strong_open', 'em_open', 's_open'):
                stack.append({'strong_open': 'bold', 'em_open': 'italic', 's_open': 'strike'}[token.type])
            elif token.type in ('strong_close', 'em_close', 's_close'):
                if stack:
                    stack.pop()
            elif token.type == 'link_open':
                stack.append('link')
            elif token.type == 'math':
                self.write_math(token.content, token.meta['display'], self.style_tags(stack))
            elif token.type == 'code_inline':
                self.insert('end', token.content, ('code',))
            elif token.type in ('softbreak', 'hardbreak'):
                self.insert('end', '\n')
            elif token.type == 'image':
                self.insert('end', '[이미지: ' + token.content + ']')
            elif token.type == 'link_close':
                if stack and stack[-1] == 'link':
                    stack.pop()
                self.insert('end', ' ')
            elif token.content:
                self.insert('end', token.content, self.style_tags(stack))

    def style_tags(self, styles):
        key = 'style_' + '_'.join(sorted(set(styles)))
        heading = next((s for s in styles if s.startswith('h')), '')
        size = {'h1': 24, 'h2': 20, 'h3': 17, 'h4': 15, 'h5': 13, 'h6': 12}.get(heading, 11)
        color = next((name for name in ('link', heading, 'bold', 'italic') if name and name in styles), 'body')
        self.tag_configure(key, font=('맑은 고딕', size, 'bold' if 'bold' in styles or heading else 'normal', 'italic' if 'italic' in styles else 'roman'),
                           foreground=self.colors[color], underline='link' in styles, overstrike='strike' in styles)
        return (key,) + (('quote',) if 'quote' in styles else ())

    def markdown(self, source):
        self.apply_preview_colors()
        styles = []
        list_stack = []
        tokens = iter(self.parser.parse(source))
        for token in tokens:
            kind = token.type
            if kind == 'table_open':
                table = []
                for item in tokens:
                    if item.type == 'table_close':
                        break
                    table.append(item)
                self.write_table(table)
            elif kind == 'heading_open':
                styles.append(token.tag)
            elif kind == 'heading_close':
                styles.pop()
                self.insert('end', '\n\n')
            elif kind == 'blockquote_open':
                styles.append('quote')
            elif kind == 'blockquote_close':
                styles.pop()
            elif kind in ('bullet_list_open', 'ordered_list_open'):
                list_stack.append(int(token.attrGet('start') or 1) if kind == 'ordered_list_open' else None)
            elif kind in ('bullet_list_close', 'ordered_list_close'):
                list_stack.pop()
            elif kind == 'list_item_open':
                number = list_stack[-1]
                self.insert('end', '  ' * (len(list_stack) - 1) + ('• ' if number is None else f'{number}. '), ('list_marker',))
                if number is not None:
                    list_stack[-1] += 1
            elif kind == 'inline':
                self.inline(token.children or [], tuple(styles))
            elif kind in ('fence', 'code_block'):
                self.insert('end', token.content + '\n', ('code',))
            elif kind == 'math_block':
                self.write_math(token.content, True)
            elif kind == 'paragraph_close':
                self.insert('end', '\n' if token.hidden else '\n\n')
            elif kind == 'hr':
                self.insert('end', '────────────────────────────────\n', ('rule',))

    def render(self, messages, store, show_thinking, question_actions=None):
        self.apply_preview_colors()
        bottom = self.yview()[1] > .98
        position = self.yview()[0]
        self.configure(state='normal')
        for frame in getattr(self, 'question_frames', []):
            frame.destroy()
        self.question_frames = []
        for frame, _ in self.tables:
            frame.destroy()
        self.tables.clear()
        self.delete('1.0', 'end')
        for tag in self.tag_names():
            if tag.startswith('attachment_'):
                self.tag_delete(tag)
        self.images.clear()
        self.math_errors.clear()
        for index, message in enumerate(messages):
            self.insert('end', ('나' if message['role'] == 'user' else 'AI') + '\n', ('role',))
            if message['role'] == 'user' and question_actions:
                self.question_frames.append(question_actions(self, index))
            if show_thinking and message.get('thinking'):
                self.insert('end', '추론\n', ('role',))
                self.markdown(message['thinking'])
                self.insert('end', '\n답변\n', ('role',))
            self.markdown(message['content'])
            for attachment in message.get('attachments', []):
                self.insert('end', '\n📎 ' + attachment['name'] + '\n')
                if attachment['kind'] == 'image':
                    try:
                        with Image.open(store.attachment_path(attachment['path'])) as original:
                            picture = original.copy()
                        picture.thumbnail((320, 180))
                        photo = ImageTk.PhotoImage(picture, master=self)
                        self.images.append(photo)
                        start = self.index('end-1c')
                        self.image_create('end', image=photo)
                        tag = 'attachment_' + str(len(self.images))
                        self.tag_add(tag, start, self.index('end-1c'))
                        self.tag_bind(tag, '<Button-1>', lambda _, item=attachment: self.open_image and self.open_image(item))
                        self.tag_bind(tag, '<Enter>', lambda _: self.configure(cursor='hand2'))
                        self.tag_bind(tag, '<Leave>', lambda _: self.configure(cursor='xterm'))
                    except (OSError, ValueError):
                        self.insert('end', '[이미지 파일 없음]')
            if message.get('error'):
                self.insert('end', '\n' + message['error'] + '\n', ('error',))
            self.insert('end', '\n')
        self.configure(state='disabled')
        self.see('end') if bottom else self.yview_moveto(position)


class ChatView(ttk.Frame):
    def __init__(self, master, controller):
        super().__init__(master)
        self.controller = controller
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        left = ttk.Frame(self, width=180, padding=(0, 0, 8, 0))
        left.grid(row=0, column=0, sticky='nsew')
        left.grid_propagate(False)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)
        ttk.Label(left, text='대화 히스토리').grid(sticky='w', pady=(0, 5))
        ttk.Button(left, text='+ 새 대화', command=controller.new).grid(sticky='ew')
        self.history_list = tk.Listbox(left, exportselection=False, width=19, height=3, relief='flat')
        self.history_list.grid(sticky='nsew', pady=8)
        self.history_list.bind('<<ListboxSelect>>', self.load_history)
        ttk.Button(left, text='저장 폴더', command=controller.open_folder).grid(sticky='ew')
        center = ttk.Frame(self)
        center.grid(row=0, column=1, sticky='nsew')
        toolbar = ttk.Frame(center)
        toolbar.pack(fill='x')
        self.fullscreen_button = ttk.Button(toolbar, text='전체화면', command=controller.toggle_fullscreen)
        self.fullscreen_button.pack(side='right')
        self.settings_button = ttk.Button(toolbar, text='설정 접기 ▶', command=controller.toggle_settings)
        self.settings_button.pack(side='right')
        self.theme_button = ttk.Button(toolbar, command=controller.toggle_theme)
        self.theme_button.pack(side='right')
        self.copy_render_button = ttk.Button(toolbar, text='Render 복사', command=lambda: controller.copy_response(rendered=True))
        self.copy_render_button.pack(side='right', padx=2)
        self.copy_markdown_button = ttk.Button(toolbar, text='Markdown 복사', command=controller.copy_response)
        self.copy_markdown_button.pack(side='right', padx=2)
        self.save_markdown_button = ttk.Button(toolbar, text='저장 .md', command=controller.export_markdown)
        self.save_markdown_button.pack(side='right', padx=4)
        ttk.Checkbutton(toolbar, text='추론 보기', variable=controller.show_thinking, command=controller.render).pack(side='left')
        ttk.Label(toolbar, textvariable=controller.model_label).pack(side='left', padx=8)
        # Bottom controls are reserved before the expanding message pane.
        actions = ttk.Frame(center)
        actions.pack(side='bottom', fill='x')
        ttk.Button(actions, text='파일 첨부', command=self.attach).pack(side='left')
        ttk.Button(actions, text='이미지 붙여넣기', command=self.paste_image).pack(side='left', padx=4)
        self.send_button = ttk.Button(actions, text='보내기', command=lambda: controller.send(self))
        self.send_button.pack(side='right')
        self.stop_button = ttk.Button(actions, text='중지', command=controller.stop, state='disabled')
        self.stop_button.pack(side='right', padx=4)
        self.prompt = ScrolledText(center, height=3, wrap='word', font=('맑은 고딕', 11), undo=True)
        self.prompt.pack(side='bottom', fill='x', pady=(4, 6))
        self.prompt.bind('<Control-Return>', lambda _: controller.send(self))
        self.prompt.bind('<<Paste>>', self.clipboard_paste)
        self.prompt.bind('<KeyRelease>', self.sync_draft)
        attachment_bar = ttk.Frame(center)
        attachment_bar.pack(side='bottom', fill='x')
        self.attachments_list = tk.Listbox(attachment_bar, height=1, exportselection=False)
        self.attachments_list.pack(side='left', fill='x', expand=True)
        self.attachments_list.bind('<Double-Button-1>', self.open_selected_image)
        ttk.Button(attachment_bar, text='선택 첨부 제거', command=self.remove_attachment).pack(side='right')
        self.attachment_thumbnails = ttk.Frame(center)
        self.attachment_thumbnails.pack(side='bottom', fill='x')
        self.attachment_photos = []
        ttk.Label(center, text='Ctrl+Enter 전송 · Enter 줄바꿈 · 이미지 Ctrl+V', font=('맑은 고딕', 9)).pack(side='bottom', anchor='w')
        self.tabs = ttk.Notebook(center)
        self.tabs.pack(fill='both', expand=True, pady=5)
        pv = ttk.Frame(self.tabs)
        md = ttk.Frame(self.tabs)
        self.tabs.add(pv, text='PV · Preview')
        self.tabs.add(md, text='Markdown')
        self.preview = Preview(pv)
        self.preview.open_image = controller.open_image
        self.preview.pack(fill='both', expand=True)
        self.source = ScrolledText(md, height=5, wrap='word', font=('Consolas', 11), state='disabled')
        self.source_question_frames = []
        self.source.pack(fill='both', expand=True)
        self.tabs.bind('<<NotebookTabChanged>>', lambda _: self.render())
        right = ttk.Frame(self, width=205, padding=(8, 0, 0, 0))
        self.settings_panel = right
        right.grid(row=0, column=2, sticky='nsew')
        right.pack_propagate(False)
        ttk.Label(right, text='토큰 · 생성 설정').pack(anchor='w')
        ttk.Label(right, textvariable=controller.stats, wraplength=190, justify='left').pack(anchor='w', pady=8)
        ttk.Label(right, text='실시간은 추정값(~)\n완료 토큰은 서버 확정값\n출력 한도는 추론+답변 합계', font=('맑은 고딕', 9)).pack(anchor='w')
        settings = ttk.Frame(right)
        settings.pack(fill='x', pady=8)
        settings.columnconfigure(1, weight=1)
        for row, (label, key, values) in enumerate([
            ('출력 한도', 'num_predict', None), ('컨텍스트', 'num_ctx', None),
            ('Temperature', 'temperature', None), ('Top P', 'top_p', None),
            ('추론', 'think', ('auto', 'off', 'on', 'low', 'medium', 'high'))]):
            ttk.Label(settings, text=label).grid(row=row, column=0, sticky='w', pady=3)
            entry = ttk.Combobox(settings, textvariable=controller.settings[key], values=values, state='readonly', width=8) if values else ttk.Entry(settings, textvariable=controller.settings[key], width=8)
            entry.grid(row=row, column=1, sticky='ew')
        ttk.Label(right, text='시스템 프롬프트').pack(anchor='w')
        self.system = ScrolledText(right, height=3, wrap='word', font=('맑은 고딕', 9))
        self.system.pack(fill='x', pady=4)
        self.system.bind('<KeyRelease>', self.sync_system)
        ttk.Label(right, text='이미지 인식은 비전 지원 모델을 선택하세요.', wraplength=190, font=('맑은 고딕', 9)).pack(anchor='w', pady=4)
        self.history_ids = []
        controller.views.append(self)
        self.update_controls()
        self.render()

    def update_controls(self):
        controller = self.controller
        self.fullscreen_button.configure(text='전체화면 복귀 · Esc' if controller.is_fullscreen else '전체화면')
        self.theme_button.configure(text='라이트 모드' if controller.app.ui_theme == 'dark' else '다크 모드')
        self.settings_button.configure(text='◀ 설정 펼치기' if controller.settings_collapsed else '설정 접기 ▶')
        if controller.settings_collapsed:
            self.settings_panel.grid_remove()
        else:
            self.settings_panel.grid()

    def open_selected_image(self, _=None):
        selected = self.attachments_list.curselection()
        if selected:
            self.controller.open_image(self.controller.attachments[selected[0]])

    def refresh_attachments(self):
        self.attachments_list.delete(0, 'end')
        for child in self.attachment_thumbnails.winfo_children():
            child.destroy()
        self.attachment_photos.clear()
        for attachment in self.controller.attachments:
            self.attachments_list.insert('end', attachment['name'])
            if attachment['kind'] != 'image':
                continue
            try:
                with Image.open(self.controller.store.attachment_path(attachment['path'])) as original:
                    picture = original.copy()
                picture.thumbnail((72, 54))
                photo = ImageTk.PhotoImage(picture, master=self)
                self.attachment_photos.append(photo)
                ttk.Button(self.attachment_thumbnails, image=photo, text=attachment['name'][:16], compound='top',
                           command=lambda item=attachment: self.controller.open_image(item)).pack(side='left', padx=2)
            except (OSError, ValueError):
                continue

    def sync_draft(self, _=None):
        self.controller.draft = self.prompt.get('1.0', 'end-1c')
        for view in self.controller.views:
            if view is not self:
                view.prompt.delete('1.0', 'end')
                view.prompt.insert('1.0', self.controller.draft)

    def sync_system(self, _=None):
        self.controller.system_prompt = self.system.get('1.0', 'end-1c')
        for view in self.controller.views:
            if view is not self:
                view.system.delete('1.0', 'end')
                view.system.insert('1.0', self.controller.system_prompt)

    def load_history(self, _):
        selection = self.history_list.curselection()
        if selection:
            self.controller.load(self.history_ids[selection[0]])

    def attach(self):
        if self.controller.generating:
            return
        paths = filedialog.askopenfilenames(parent=self, title='대화에 첨부할 파일', filetypes=[('지원 파일', '*.png *.jpg *.jpeg *.webp *.bmp *.gif *.txt *.md *.csv *.tsv *.json *.pdf *.docx *.py *.r *.js *.html *.yaml *.yml *.log *.xml *.tex *.css'), ('모든 파일', '*.*')])
        for path in paths:
            self.controller.attach(path=path)

    def paste_image(self):
        return self.clipboard_paste(explicit=True)

    def clipboard_paste(self, _=None, explicit=False):
        if self.controller.generating:
            return None
        try:
            value = ImageGrab.grabclipboard()
            if isinstance(value, Image.Image):
                self.controller.attach(image=value)
                return 'break'
            if isinstance(value, list):
                for path in value:
                    self.controller.attach(path=path)
                return 'break'
            if explicit:
                messagebox.showinfo('이미지 붙여넣기', '클립보드에 이미지가 없습니다.', parent=self)
        except (OSError, tk.TclError) as exc:
            if explicit:
                messagebox.showerror('이미지 붙여넣기', str(exc), parent=self)
        # Let Tk handle ordinary text; synchronize after the default paste.
        self.after_idle(self.sync_draft)
        return None

    def remove_attachment(self):
        selected = self.attachments_list.curselection()
        if selected and not self.controller.generating:
            self.controller.attachments.pop(selected[0])
            self.controller.refresh_attachments()

    def question_actions(self, target, index):
        frame = ttk.Frame(target)
        for label, action in [('질문복사', 'copy'), ('다시질문', 'resend'), ('질문편집', 'edit'), ('질문지우기', 'delete')]:
            ttk.Button(frame, text=label, width=9,
                       state='disabled' if self.controller.generating and action != 'copy' else 'normal',
                       command=lambda key=action: self.controller.question_action(index, key, self)).pack(side='left', padx=(0, 3))
        target.window_create('end', window=frame)
        target.insert('end', '\n')
        return frame

    def render(self):
        controller = self.controller
        messages = controller.session['messages']
        if self.tabs.index(self.tabs.select()) == 0:
            self.preview.render(messages, controller.store, controller.show_thinking.get(), self.question_actions)
        else:
            bottom = self.source.yview()[1] > .98
            position = self.source.yview()[0]
            self.source.configure(state='normal')
            for frame in self.source_question_frames:
                frame.destroy()
            self.source_question_frames.clear()
            self.source.delete('1.0', 'end')
            for index, message in enumerate(messages):
                self.source.insert('end', '## ' + ('나' if message['role'] == 'user' else 'AI') + '\n\n')
                if message['role'] == 'user':
                    self.source_question_frames.append(self.question_actions(self.source, index))
                if controller.show_thinking.get() and message.get('thinking'):
                    self.source.insert('end', '<추론>\n' + message['thinking'] + '\n</추론>\n\n')
                self.source.insert('end', message['content'] + '\n\n')
                for attachment in message.get('attachments', []):
                    self.source.insert('end', f"{'!' if attachment['kind'] == 'image' else ''}[{attachment['name']}]({attachment['path']})\n")
                if message.get('error'):
                    self.source.insert('end', '> ' + message['error'] + '\n')
            self.source.configure(state='disabled')
            self.source.see('end') if bottom else self.source.yview_moveto(position)
        self.send_button.configure(state='disabled' if controller.generating else 'normal')
        self.stop_button.configure(state='normal' if controller.generating else 'disabled')


class DesktopChat:
    def __init__(self, app, root):
        import threading
        self.app = app
        self.store = ChatStore(root)
        os.environ.setdefault('MPLCONFIGDIR', str(self.store.root.parent / 'math-cache'))
        self.views = []
        self.is_fullscreen = False
        self.settings_collapsed = False
        self.session = self.empty_session()
        self.attachments = []
        self.draft = ''
        self.system_prompt = ''
        self.generating = False
        self.cancel = threading.Event()
        self.show_thinking = tk.BooleanVar(app, value=True)
        self.model_label = tk.StringVar(app, value=app.selected.get())
        self.stats = tk.StringVar(app, value='입력 —\n추론 ~0 · 답변 ~0\n총 생성 — · 0.0초')
        self.settings = {key: tk.StringVar(app, value=value) for key, value in dict(
            num_predict=app.performance.get('num_predict', 4096), num_ctx=app.performance.get('context_length', 4096),
            temperature='0.7', top_p='0.9', think='auto').items()}
        self.paint_pending = None

    @staticmethod
    def empty_session():
        return dict(id=uuid.uuid4().hex, title='새 대화', model='', updated='', messages=[])

    def save(self):
        if not self.session['messages']:
            return
        try:
            self.store.save(self.session)
            self.refresh_history()
        except OSError as exc:
            messagebox.showerror('대화 저장 실패', str(exc), parent=self.app)

    def export_markdown(self):
        if not self.session['messages']:
            messagebox.showinfo('Markdown 저장', '저장할 대화가 없습니다.', parent=self.app)
            return
        filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', self.session['title']).strip(' .')[:100] or '대화'
        if filename.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL',
                                                        *(f'COM{i}' for i in range(1, 10)),
                                                        *(f'LPT{i}' for i in range(1, 10))}:
            filename = '_' + filename
        destination = filedialog.asksaveasfilename(
            parent=self.app, title='대화를 Markdown 파일로 저장',
            initialfile=filename + '.md', defaultextension='.md',
            filetypes=[('Markdown 파일', '*.md'), ('모든 파일', '*.*')])
        if not destination:
            return
        try:
            self.store.export(self.session, destination)
        except (OSError, ValueError) as exc:
            messagebox.showerror('Markdown 저장 실패', str(exc), parent=self.app)
            return
        self.app.log('Markdown 저장 완료: ' + destination)
        messagebox.showinfo('Markdown 저장 완료', '저장했습니다.\n' + destination, parent=self.app)

    def copy_response(self, rendered=False):
        source = next((m['content'] for m in reversed(self.session['messages'])
                       if m['role'] == 'assistant' and m.get('content')), '')
        if not source:
            messagebox.showinfo('응답 복사', '복사할 응답이 없습니다.', parent=self.app)
            return
        try:
            if rendered:
                from response_clipboard import copy_rendered
                copy_rendered(self.app, source, markdown_parser())
            else:
                self.app.clipboard_clear()
                self.app.clipboard_append(source)
            self.app.log(('Render' if rendered else 'Markdown') + ' 복사 완료 (최근 응답)')
        except (OSError, tk.TclError) as exc:
            messagebox.showerror('응답 복사 실패', str(exc), parent=self.app)

    def question_action(self, index, action, view):
        messages = self.session['messages']
        if not 0 <= index < len(messages) or messages[index]['role'] != 'user':
            return
        message = messages[index]
        if action == 'copy':
            try:
                self.app.clipboard_clear()
                self.app.clipboard_append(message['content'])
            except tk.TclError as exc:
                messagebox.showerror('질문복사 실패', str(exc), parent=self.app)
            return
        if self.generating:
            return
        if action == 'delete':
            del messages[index]
            self.app.history = self.store.api_messages(messages)
            # Persist even when the removed question was the last message.
            try:
                self.store.save(self.session)
                self.refresh_history()
            except OSError as exc:
                messagebox.showerror('대화 저장 실패', str(exc), parent=self.app)
            self.render()
        elif action in ('edit', 'resend'):
            if action == 'resend' and {'chat', 'server', 'console', 'pull'} & self.app.busy:
                return
            self.draft = message['content']
            self.attachments = [dict(item) for item in message.get('attachments', [])]
            for item in self.views:
                item.prompt.delete('1.0', 'end')
                item.prompt.insert('1.0', self.draft)
            self.refresh_attachments()
            view.prompt.focus_set()
            view.prompt.mark_set('insert', 'end-1c')
            view.prompt.see('end')
            if action == 'resend':
                self.send(view)

    def refresh_history(self):
        sessions = self.store.list()
        for view in self.views:
            view.history_ids = [item[1] for item in sessions]
            view.history_list.delete(0, 'end')
            for updated, session_id, title in sessions:
                view.history_list.insert('end', updated[5:16].replace('T', ' ') + ' ' + title)
            if self.session['id'] in view.history_ids:
                view.history_list.selection_set(view.history_ids.index(self.session['id']))

    def new(self):
        if self.generating:
            return
        self.save()
        self.session = self.empty_session()
        self.attachments = []
        self.draft = ''
        self.app.history = []
        for view in self.views:
            view.prompt.delete('1.0', 'end')
        self.refresh_attachments()
        self.refresh_history()
        self.render()

    def load(self, session_id):
        if self.generating or session_id == self.session['id']:
            return
        try:
            loaded = self.store.load(session_id)
            self.save()
            self.session = loaded
            self.system_prompt = loaded.get('system_prompt', '')
            self.attachments = []
            self.draft = ''
            for view in self.views:
                view.prompt.delete('1.0', 'end')
                view.system.delete('1.0', 'end')
                view.system.insert('1.0', self.system_prompt)
            self.refresh_attachments()
            self.model_label.set('저장 모델: ' + loaded.get('model', '') + ' · 현재: ' + self.app.selected.get())
            self.app.history = self.store.api_messages(loaded['messages'])
            self.refresh_history()
            self.render()
        except (OSError, ValueError, KeyError) as exc:
            messagebox.showerror('대화 불러오기', str(exc), parent=self.app)

    def open_folder(self):
        if os.name == 'nt':
            os.startfile(str(self.store.root))
        else:
            import webbrowser
            webbrowser.open(self.store.root.as_uri())

    def fullscreen(self):
        app = self.app
        if self.is_fullscreen:
            return
        self._window_restore = (app.geometry(), app.state(), app.overrideredirect())
        self._window_rect_restore = None
        monitor_bounds = None
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            class MonitorInfo(ctypes.Structure):
                _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                            ('work', wintypes.RECT), ('flags', wintypes.DWORD)]
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.GetAncestor.restype = wintypes.HWND
            user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.MonitorFromWindow.restype = wintypes.HANDLE
            user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
            hwnd = user32.GetAncestor(app.winfo_id(), 2)
            user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            window_rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(window_rect)):
                self._window_rect_restore = (window_rect.left, window_rect.top,
                                             window_rect.right - window_rect.left,
                                             window_rect.bottom - window_rect.top)
            info = MonitorInfo()
            info.size = ctypes.sizeof(info)
            if user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info)):
                rect = info.monitor
                monitor_bounds = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
        if not hasattr(app, 'full_chat_view'):
            page = ttk.Frame(app.workspace_tabs, padding=10)
            app.workspace_tabs.add(page, text='대화 전체화면')
            app.full_chat_view = ChatView(page, self)
            app.full_chat_view.pack(fill='both', expand=True)
            app.full_chat_view.prompt.insert('1.0', self.draft)
            app.full_chat_view.system.insert('1.0', self.system_prompt)
            self.refresh_history()
            self.refresh_attachments()
        app.workspace_tabs.pack(fill='both', expand=True)
        app.workspace_tabs.configure(style='TNotebook')
        app.workspace_tabs.select(app.full_chat_view.master)
        if monitor_bounds:
            # Tk fullscreen can select the primary monitor. Use this window's
            # monitor bounds, including negative desktop coordinates, directly.
            app.state('normal')
            app.overrideredirect(True)
            app.update_idletasks()
            user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, wintypes.UINT]
            hwnd = user32.GetAncestor(app.winfo_id(), 2)
            user32.SetWindowPos(hwnd, None, *monitor_bounds, 0x0040)
        else:
            app.attributes('-fullscreen', True)
        self.is_fullscreen = True
        if not getattr(self, '_escape_binding', None):
            self._escape_binding = app.bind('<Escape>', lambda _: self.exit_fullscreen(), add='+')
        for view in self.views:
            view.update_controls()
        app.full_chat_view.prompt.focus_set()

    def exit_fullscreen(self):
        if not self.is_fullscreen:
            return
        self.app.attributes('-fullscreen', False)
        geometry, state, override = self._window_restore
        self.app.overrideredirect(override)
        self.app.geometry(geometry)
        if self._window_rect_restore:
            import ctypes
            self.app.update_idletasks()
            user32 = ctypes.windll.user32
            hwnd = user32.GetAncestor(self.app.winfo_id(), 2)
            user32.SetWindowPos(hwnd, None, *self._window_rect_restore, 0x0060)
        self.app.state(state)
        self.is_fullscreen = False
        self.app.workspace_tabs.select(0)
        self.app.workspace_tabs.configure(style='Workspace.TNotebook')
        for view in self.views:
            view.update_controls()

    def toggle_fullscreen(self):
        self.exit_fullscreen() if self.is_fullscreen else self.fullscreen()

    def toggle_settings(self):
        self.settings_collapsed = not self.settings_collapsed
        for view in self.views:
            view.update_controls()

    def toggle_theme(self):
        self.app.toggle_theme()

    def open_image(self, attachment):
        if attachment['kind'] != 'image':
            return
        try:
            with Image.open(self.store.attachment_path(attachment['path'])) as original:
                picture = original.copy()
        except (OSError, ValueError) as exc:
            messagebox.showerror('이미지 열기', str(exc), parent=self.app)
            return
        window = tk.Toplevel(self.app)
        window.title(attachment['name'])
        window.geometry('900x650')
        ttk.Label(window, text=attachment['name']).pack(anchor='w', padx=10, pady=6)
        canvas = tk.Canvas(window, highlightthickness=0)
        canvas.pack(fill='both', expand=True)
        def resize(event):
            fitted = picture.copy()
            fitted.thumbnail((max(1, event.width - 20), max(1, event.height - 20)))
            canvas.photo = ImageTk.PhotoImage(fitted, master=canvas)
            canvas.delete('all')
            canvas.create_image(event.width // 2, event.height // 2, image=canvas.photo)
        canvas.bind('<Configure>', resize)
        window.bind('<Escape>', lambda _: window.destroy())
        window.focus_set()

    def attach(self, path=None, image=None):
        if self.generating:
            return
        try:
            if len(self.attachments) >= 8:
                raise ValueError('메시지당 최대 8개 파일을 첨부하세요.')
            self.attachments.append(self.store.attach(self.session['id'], path, image))
            self.refresh_attachments()
        except Exception as exc:
            messagebox.showerror('첨부 실패', str(exc), parent=self.app)

    def refresh_attachments(self):
        for view in self.views:
            view.refresh_attachments()

    def render(self):
        self.paint_pending = None
        for view in self.views:
            view.render()

    def update(self, content, thinking, counts, started):
        message = self.session['messages'][-1]
        message['content'] = content
        message['thinking'] = thinking
        elapsed = time.monotonic() - started
        answer = max(1, len(content) // 3) if content else 0
        reasoning = max(1, len(thinking) // 3) if thinking else 0
        total = counts.get('eval_count')
        duration = counts.get('eval_duration', 0) / 1e9
        speed = f'{total / duration:.1f} token/s' if total is not None and duration else f'~{(answer + reasoning) / max(.1, elapsed):.1f} token/s'
        self.stats.set(f"입력 {counts.get('prompt_eval_count', '—')}\n추론 ~{reasoning} · 답변 ~{answer}\n총 생성 {total if total is not None else '~' + str(answer + reasoning)}\n{elapsed:.1f}초 · {speed}")
        message['metrics'] = dict(counts, estimated_thinking=reasoning, estimated_answer=answer, elapsed=elapsed)
        if self.paint_pending is None:
            self.paint_pending = self.app.after(180, self.render)

    def stop(self):
        if self.generating:
            self.cancel.set()
            self.stats.set(self.stats.get() + '\n중지 요청 중…')

    def send(self, view=None):
        app = self.app
        if self.generating or {'chat', 'server', 'console', 'pull'} & app.busy:
            return 'break'
        view = view or self.views[0]
        text = view.prompt.get('1.0', 'end-1c').strip()
        if not text and not self.attachments:
            return 'break'
        model = app.selected.get()
        if not app.online or not model:
            messagebox.showinfo('모델 선택', '서버를 시작하고 설치된 모델을 선택하세요.', parent=app)
            return 'break'
        try:
            options = dict(num_predict=int(self.settings['num_predict'].get()), num_ctx=int(self.settings['num_ctx'].get()), temperature=float(self.settings['temperature'].get()), top_p=float(self.settings['top_p'].get()))
            if not 1 <= options['num_predict'] <= 131072 or not 128 <= options['num_ctx'] <= 1048576 or not 0 <= options['temperature'] <= 2 or not 0 < options['top_p'] <= 1:
                raise ValueError('출력 한도 1~131072, 컨텍스트 128~1048576, Temperature 0~2, Top P 0 초과~1을 입력하세요.')
            user = dict(role='user', content=text or '첨부한 자료를 설명해 주세요.', attachments=list(self.attachments))
            messages = self.store.api_messages(self.session['messages'] + [user])
            self.system_prompt = view.system.get('1.0', 'end-1c').strip()
            if self.system_prompt:
                messages.insert(0, dict(role='system', content=self.system_prompt))
            request = dict(model=model, messages=messages, stream=True)
            request.update(chat_performance(effective_performance({'performance': app.performance, 'model_profiles': app.model_profiles}, model), model))
            request['options'].update(options)
            think = self.settings['think'].get()
            if think != 'auto':
                request['think'] = {'on': True, 'off': False}.get(think, think)
                if model.split(':')[0].split('/')[-1] == 'gpt-oss' and think == 'off':
                    request['think'] = 'low'
            if model in app.safe_draft_models:
                request['options']['draft_num_predict'] = 0
        except (OSError, ValueError, KeyError) as exc:
            messagebox.showerror('대화 설정 / 첨부', str(exc), parent=app)
            return 'break'
        self.session['model'] = model
        self.session['system_prompt'] = self.system_prompt
        if not self.session['messages']:
            self.session['title'] = user['content'].replace('\n', ' ')[:50]
        self.session['messages'].extend([user, dict(role='assistant', content='', thinking='')])
        self.attachments = []
        self.draft = ''
        for item in self.views:
            item.prompt.delete('1.0', 'end')
        self.refresh_attachments()
        self.generating = True
        self.cancel.clear()
        self.model_label.set(model)
        self.stats.set('입력 —\n추론 ~0 · 답변 ~0\n모델 응답 대기…')
        self.render()
        self.save()
        app.models.configure(state='disabled')
        app.begin_model_loading('chat', model)
        app.access_log('AI 요청', f'model={model} · messages={len(messages)} · attachments={len(user["attachments"])}\n질문: {user["content"]}')
        client = app.client
        started = time.monotonic()

        def work():
            content, thinking, counts = '', '', {}
            last = 0
            ready, complete = False, False
            error = ''
            try:
                for item in client.stream('/api/chat', request, self.cancel):
                    if self.cancel.is_set():
                        break
                    message = item.get('message', {})
                    content += message.get('content') or ''
                    thinking += message.get('thinking') or ''
                    counts.update({key: item[key] for key in ('prompt_eval_count', 'eval_count', 'eval_duration', 'total_duration') if key in item})
                    if not ready and (content or thinking or item.get('done')):
                        ready = True
                        app.emit(app.finish_model_loading, 'chat', True)
                    if time.monotonic() - last >= .1:
                        app.emit(self.update, content, thinking, dict(counts), started)
                        last = time.monotonic()
                    complete = item.get('done', False)
                if not self.cancel.is_set() and not complete:
                    raise RuntimeError('완료 응답 없이 연결이 종료되었습니다.')
                if not self.cancel.is_set() and not content:
                    raise RuntimeError('답변이 없습니다. 출력 한도를 늘리거나 추론 설정을 조정하세요.')
            except Exception as exc:
                if not self.cancel.is_set():
                    error = str(exc)
            finally:
                if not ready:
                    app.emit(app.finish_model_loading, 'chat', False)
            return content, thinking, counts, error, self.cancel.is_set()

        def done(result):
            content, thinking, counts, error, stopped = result
            self.update(content, thinking, counts, started)
            self.session['messages'][-1]['error'] = '사용자가 생성을 중지했습니다.' if stopped else error
            self.generating = False
            app.models.configure(state='readonly')
            app.history = self.store.api_messages(self.session['messages'])
            self.save()
            self.render()
            if error:
                self.stats.set(self.stats.get() + '\n응답 실패')
            elif stopped:
                self.stats.set(self.stats.get() + '\n중지됨')
            app.access_log('AI 응답', f'model={model} · {time.monotonic() - started:.2f}초 · {len(content)}자' + (f' · {error}' if error else ''))

        app.job('chat', work, done)
        return 'break'
