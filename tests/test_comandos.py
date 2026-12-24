"""Comandos falados, sem captura nem inserção nativa."""

import unittest

from voz_local.core import Settings, clean_text


class SpokenCommandTests(unittest.TestCase):
    def check(self, raw, expected):
        settings = Settings(spoken_commands=True, cleanup=False)
        self.assertEqual(clean_text(raw, settings)[0], expected)

    def test_question(self):
        self.check('Oi Ana vírgula tudo bem ponto de interrogação', 'Oi Ana, tudo bem?')

    def test_duplicate_punctuation(self):
        self.check('Oi Ana, vírgula, tudo bem?', 'Oi Ana, tudo bem?')

    def test_period(self):
        self.check('Confirmado ponto final Até amanhã', 'Confirmado. Até amanhã')

    def test_newline(self):
        self.check('Primeira linha nova linha segunda linha', 'Primeira linha\nSegunda linha')

    def test_paragraph(self):
        self.check('Fim do assunto novo parágrafo outro assunto', 'Fim do assunto\n\nOutro assunto')

    def test_colon(self):
        self.check('Atenção dois pontos o prazo é amanhã', 'Atenção: o prazo é amanhã')

    def test_semicolon(self):
        self.check('Comprei leite ponto e vírgula pão', 'Comprei leite; pão')

    def test_exclamation(self):
        self.check('Que ótimo ponto de exclamação', 'Que ótimo!')

    def test_parentheses(self):
        self.check(
            'o valor abre parênteses sem desconto fecha parênteses é alto', 'O valor (sem desconto) é alto'
        )

    def test_quotes(self):
        self.check('ele disse abre aspas não vou fecha aspas e saiu', 'Ele disse “não vou” e saiu')

    def test_money_preserved(self):
        self.check('Não autorizei R$ 1.500,00 vírgula obrigado', 'Não autorizei R$ 1.500,00, obrigado')

    def test_optional_prefix(self):
        self.check('Comando vírgula funciona como antes', ', funciona como antes')

    def test_time_preserved(self):
        self.check('Pode ser às 10:30 ponto final', 'Pode ser às 10:30.')

    def test_no_commands(self):
        self.check('Sem comandos aqui.', 'Sem comandos aqui.')

    def test_disabled(self):
        self.assertEqual(
            clean_text('Oi vírgula tudo bem', Settings(spoken_commands=False))[0], 'Oi vírgula tudo bem'
        )

    def test_negation_and_value(self):
        self.check('Não pague 300 reais ponto final', 'Não pague 300 reais.')

    def test_cleanup_and_fillers(self):
        settings = Settings(spoken_commands=True, cleanup=True, remove_fillers=True)
        self.assertEqual(clean_text('Hum, oi vírgula tudo bem', settings)[0], 'oi, tudo bem')


if __name__ == '__main__':
    unittest.main()
