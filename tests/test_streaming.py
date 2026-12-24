import unittest
from voz_local.streaming import StreamingPreview, agree, preview_text


class PreviewTests(unittest.TestCase):
    def test_requires_two_hypotheses(self):
        p = StreamingPreview()
        p.feed('Bom dia Ana')
        self.assertEqual(p.stable, '')
        self.assertEqual(p.tentative, 'Bom dia Ana')
        p.feed('Bom dia Ana')
        self.assertEqual(p.stable, 'Bom dia Ana')
        self.assertEqual(p.tentative, '')

    def test_changed_end(self):
        p = StreamingPreview()
        p.feed('Vou mandar amanhã')
        p.feed('Vou mandar na quinta')
        self.assertEqual(p.stable, 'Vou mandar')
        self.assertEqual(p.tentative, 'na quinta')
        p.feed('Vou mandar na quinta-feira')
        self.assertEqual(p.stable, 'Vou mandar na')
        self.assertEqual(p.tentative, 'quinta-feira')

    def test_stable_never_shrinks_or_changes(self):
        p = StreamingPreview()
        p.feed('Não envie a proposta')
        p.feed('Não envie a proposta')
        for text in ['Não', '', 'Envie outra coisa', 'Não envie a proposta antiga']:
            p.feed(text)
            self.assertTrue(p.stable.startswith('Não envie a proposta'))

    def test_empty_clears_tentative_not_stable(self):
        p = StreamingPreview()
        p.feed('Olá tudo')
        p.feed('Olá bem')
        p.feed('')
        self.assertEqual(p.stable, 'Olá')
        self.assertEqual(p.tentative, '')
        p.feed('Olá novamente')
        self.assertEqual(p.tentative, 'novamente')

    def test_case_punctuation_and_unicode(self):
        self.assertEqual(agree(['Olá,', 'NÃO', 'café.'], ['olá', 'não!', 'cafe\u0301']), 3)

    def test_window_freezes_old_stable_without_duplication(self):
        p = StreamingPreview()
        p.feed('Uma frase no início e outra no fim')
        p.feed('Uma frase no início e outra no fim')
        p.feed('e outra no fim da janela', window_start=0.6)
        self.assertEqual(p.frozen_count, 4)
        self.assertEqual(p.stable, 'Uma frase no início e outra no fim')
        self.assertEqual(p.tentative, 'da janela')
        p.feed('outra no fim da janela', window_start=1.2)
        self.assertEqual(p.stable, 'Uma frase no início e outra no fim da janela')

    def test_window_without_overlap_needs_two_new_hypotheses(self):
        p = StreamingPreview()
        p.feed('Texto antigo')
        p.feed('Texto antigo')
        p.feed('Conteúdo novo', window_start=21)
        self.assertEqual(p.stable, 'Texto antigo')
        p.feed('Conteúdo novo', window_start=21)
        self.assertEqual(p.stable, 'Texto antigo Conteúdo novo')

    def test_cut_advances_window_without_losing_or_repeating(self):
        p = StreamingPreview()
        p.feed('um dois tres quatro cinco')
        p.feed('um dois tres quatro cinco seis')
        self.assertTrue(p.cut(3, 4.0))
        self.assertEqual((p.in_window, p.frozen_count), (2, 3))
        p.feed('quatro cinco seis sete', window_start=4.0)
        self.assertEqual(p.stable, 'um dois tres quatro cinco seis')
        p.feed('quatro cinco seis sete oito', window_start=4.0)
        self.assertEqual(p.stable, 'um dois tres quatro cinco seis sete')

    def test_cut_is_checked_against_the_next_hypothesis(self):
        # O corte pegou uma palavra a menos: a hipótese ainda traz "tres" no começo.
        p = StreamingPreview()
        p.feed('um dois tres quatro cinco')
        p.feed('um dois tres quatro cinco seis')
        p.cut(3, 4.0)
        p.feed('tres quatro cinco seis sete', window_start=4.0)
        self.assertEqual(p.stable, 'um dois tres quatro cinco seis')
        p.feed('tres quatro cinco seis sete oito', window_start=4.0)
        self.assertEqual(p.stable, 'um dois tres quatro cinco seis sete')

    def test_cut_refuses_unconfirmed_words_or_same_window(self):
        p = StreamingPreview()
        p.feed('um dois')
        p.feed('um dois tres')
        self.assertFalse(p.cut(3, 4.0))
        self.assertFalse(p.cut(1, 0.0))
        self.assertEqual(p.in_window, 2)

    def test_sliding_window_finds_overlap_after_a_cut_first_word(self):
        p = StreamingPreview()
        p.feed('um dois tres quatro cinco')
        p.feed('um dois tres quatro cinco seis')
        p.feed('ois tres quatro cinco seis sete', window_start=1.0)
        self.assertEqual(p.stable, 'um dois tres quatro cinco seis')
        p.feed('ois tres quatro cinco seis sete oito', window_start=1.0)
        self.assertEqual(p.stable, 'um dois tres quatro cinco seis sete')

    def test_hallucination_only_preview(self):
        self.assertEqual(preview_text('Obrigado.'), '')
        self.assertEqual(preview_text('Legendas pela comunidade'), '')
        self.assertEqual(preview_text('[BLANK_AUDIO] [SILENCE]'), '')
        self.assertEqual(preview_text('Obrigado pela ajuda.'), 'Obrigado pela ajuda.')

    def test_reset(self):
        p = StreamingPreview()
        p.feed('uma frase')
        p.feed('uma frase')
        p.reset()
        self.assertEqual((p.stable, p.tentative, p.frozen_count), ('', '', 0))


if __name__ == '__main__':
    unittest.main()
