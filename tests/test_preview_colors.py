import tkinter as tk
import unittest

from chat_workspace import Preview
from dark_theme import apply_dark_theme


class PreviewColorTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.preview = Preview(self.root)

    def tearDown(self):
        self.root.update_idletasks()
        self.root.destroy()

    def paint(self, mode):
        apply_dark_theme(self.root, mode)
        self.preview.render([{'role': 'assistant', 'content':
            '# 큰 제목\n\n## **강조 제목**\n\n본문 **중요** *설명* [참고](https://example.com) `코드`\n\n'
            '- 목록 항목\n\n> 인용\n\n| 항목 | 값 |\n| --- | --- |\n| **표 강조** | 내용 |'}], None, False)

    def test_semantic_colors_and_table_emphasis_in_both_themes(self):
        palettes = []
        for mode in ('light', 'dark'):
            self.paint(mode)
            body = self.preview.cget('foreground')
            tags = ('style_h1', 'style_bold_h2', 'style_bold', 'style_italic', 'style_link', 'code', 'list_marker', 'quote')
            for tag in tags:
                self.assertTrue(self.preview.tag_ranges(tag), (mode, tag))
                self.assertNotEqual(self.preview.tag_cget(tag, 'foreground'), body, (mode, tag))
            colors = [self.preview.tag_cget(tag, 'foreground') for tag in tags]
            self.assertGreaterEqual(len(set(colors)), 5)
            self.assertEqual(self.preview.tag_cget('style_link', 'underline'), '1')
            self.assertNotEqual(self.preview.tag_cget('code', 'background'), self.preview.cget('background'))
            _, rows = self.preview.tables[0]
            self.assertEqual(rows[1][0].tag_cget('style_bold', 'foreground'), self.preview.tag_cget('style_bold', 'foreground'))
            palettes.append(colors)
        self.assertNotEqual(palettes[0], palettes[1])


if __name__ == '__main__':
    unittest.main()
