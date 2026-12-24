"""Atalhos de texto: correspondência da fala inteira e limites do cadastro."""

import unittest

from voz_local.core import Settings, match_snippet


class SnippetTests(unittest.TestCase):
    def test_punctuation_and_spaces(self):
        self.assertEqual(match_snippet('Meu e-mail.', {'meu email': 'x@y'}), ('meu email', 'x@y'))

    def test_case_and_accents(self):
        for raw in ('ASSINATURA', 'assinatúra'):
            self.assertEqual(match_snippet(raw, {'assinatura': 'texto'}), ('assinatura', 'texto'))

    def test_inside_sentence_does_not_match(self):
        self.assertIsNone(match_snippet('mande meu email para ele', {'meu email': 'x@y'}))

    def test_empty_speech(self):
        self.assertIsNone(match_snippet('', {'meu email': 'x@y'}))

    def test_validation(self):
        invalid = [{str(i): 'x' for i in range(51)}, {'a' * 61: 'x'}, {'meu email': 'x', 'Meu e-mail': 'y'}]
        for snippets in invalid:
            with self.subTest(snippets=snippets), self.assertRaises(ValueError):
                Settings(snippets=snippets).validate()

    def test_default_empty(self):
        self.assertEqual(Settings().snippets, {})


if __name__ == '__main__':
    unittest.main()
