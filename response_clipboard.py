"""Markdown response export and native rich HTML clipboard support."""
import html
import os
import base64
from html.parser import HTMLParser


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.pre = False

    def handle_data(self, data):
        if self.pre or data.strip() or '\n' not in data:
            self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == 'br':
            self.parts.append('\n')
        elif tag == 'li':
            self.parts.append('• ')
        elif tag == 'pre':
            self.pre = True
        elif tag == 'img':
            self.parts.append(dict(attrs).get('alt', ''))

    def handle_endtag(self, tag):
        if tag == 'pre':
            self.pre = False
        if tag in ('td', 'th'):
            self.parts.append('\t')
        elif tag in ('p', 'div', 'tr', 'li', 'pre', 'blockquote', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self.parts.append('\n')


def response_formats(source, parser):
    # Custom math tokens need an HTML rule as well as the native PV renderer.
    def math_rule(tokens, index, options, env):
        source = tokens[index].content
        try:
            from chat_workspace import math_png
            data = base64.b64encode(math_png(source, '#000000')).decode('ascii')
            return '<img alt="' + html.escape(source, quote=True) + '" src="data:image/png;base64,' + data + '">'
        except Exception:
            return '<span>' + html.escape(source) + '</span>'
    parser.renderer.rules['math'] = math_rule
    parser.renderer.rules['math_block'] = math_rule
    fragment = parser.render(source)
    fragment = fragment.replace('<table>', '<table style="border-collapse:collapse;border:1px solid #64748b">')
    for tag in ('th', 'td'):
        fragment = fragment.replace('<' + tag + '>', '<' + tag + ' style="border:1px solid #64748b;padding:6px 10px">')
        fragment = fragment.replace('<' + tag + ' style="text-align:', '<' + tag + ' style="border:1px solid #64748b;padding:6px 10px;text-align:')
    plain = PlainText()
    plain.feed(fragment)
    return fragment, ''.join(plain.parts).strip()


def html_clipboard_payload(fragment):
    prefix = '<html><head><meta charset="utf-8"></head><body><!--StartFragment-->'
    suffix = '<!--EndFragment--></body></html>'
    template = ('Version:0.9\r\nStartHTML:{:010d}\r\nEndHTML:{:010d}\r\n'
                'StartFragment:{:010d}\r\nEndFragment:{:010d}\r\n')
    start = len(template.format(0, 0, 0, 0).encode('ascii'))
    fragment_start = start + len(prefix.encode('utf-8'))
    fragment_end = fragment_start + len(fragment.encode('utf-8'))
    end = fragment_end + len(suffix.encode('utf-8'))
    return template.format(start, end, fragment_start, fragment_end).encode('ascii') + (prefix + fragment + suffix).encode('utf-8')


def copy_rendered(owner, source, parser):
    fragment, plain = response_formats(source, parser)
    if os.name != 'nt':
        owner.clipboard_clear()
        owner.clipboard_append(plain)
        owner.clipboard_append(fragment, type='text/html')
        return
    import ctypes as c
    from ctypes import wintypes as w
    user, kernel = c.WinDLL('user32', use_last_error=True), c.WinDLL('kernel32', use_last_error=True)
    user.OpenClipboard.argtypes = [w.HWND]
    user.OpenClipboard.restype = w.BOOL
    user.EmptyClipboard.restype = w.BOOL
    user.CloseClipboard.restype = w.BOOL
    user.RegisterClipboardFormatW.argtypes = [w.LPCWSTR]
    user.RegisterClipboardFormatW.restype = w.UINT
    user.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
    user.SetClipboardData.restype = w.HANDLE
    kernel.GlobalAlloc.argtypes = [w.UINT, c.c_size_t]
    kernel.GlobalAlloc.restype = w.HGLOBAL
    kernel.GlobalLock.argtypes = [w.HGLOBAL]
    kernel.GlobalLock.restype = c.c_void_p
    kernel.GlobalUnlock.argtypes = [w.HGLOBAL]
    kernel.GlobalFree.argtypes = [w.HGLOBAL]
    kernel.GlobalFree.restype = w.HGLOBAL
    rich_format = user.RegisterClipboardFormatW('HTML Format')
    if not rich_format:
        raise c.WinError(c.get_last_error())
    buffers = []
    try:
        for format_id, data in ((13, plain.encode('utf-16-le') + b'\0\0'),
                                (rich_format, html_clipboard_payload(fragment) + b'\0')):
            handle = kernel.GlobalAlloc(0x0002, len(data))
            if not handle:
                raise c.WinError(c.get_last_error())
            buffers.append([format_id, handle])
            pointer = kernel.GlobalLock(handle)
            if not pointer:
                raise c.WinError(c.get_last_error())
            c.memmove(pointer, data, len(data))
            kernel.GlobalUnlock(handle)
        if not user.OpenClipboard(owner.winfo_id()):
            raise c.WinError(c.get_last_error())
        try:
            if not user.EmptyClipboard():
                raise c.WinError(c.get_last_error())
            for item in buffers:
                if not user.SetClipboardData(*item):
                    raise c.WinError(c.get_last_error())
                item[1] = None  # Clipboard owns the allocation after success.
        finally:
            user.CloseClipboard()
    finally:
        for _, handle in buffers:
            if handle:
                kernel.GlobalFree(handle)
