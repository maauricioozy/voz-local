"""Busca local de trecho, com normalização e ordem dos ditados."""

import tempfile
import unittest
from pathlib import Path

from voz_local.core import LocalStore, Settings


class HistorySearchTests(unittest.TestCase):
    def test_search_ignores_accents_and_case(self):
        with tempfile.TemporaryDirectory() as directory:
            store = LocalStore(Path(directory))
            settings = Settings(history_enabled=True, metrics_enabled=False)
            store.add('Reunião amanhã', 'Reunião amanhã', {}, settings)
            self.assertEqual([r['text'] for r in store.search('REUNIAO')], ['Reunião amanhã'])

    def test_empty_search_returns_newest_first(self):
        with tempfile.TemporaryDirectory() as directory:
            store = LocalStore(Path(directory))
            settings = Settings(history_enabled=True, metrics_enabled=False)
            for text in ('Primeiro ditado', 'Segundo ditado'):
                store.add(text, text, {}, settings)
            self.assertEqual([r['text'] for r in store.search()], ['Segundo ditado', 'Primeiro ditado'])


if __name__ == '__main__':
    unittest.main()
