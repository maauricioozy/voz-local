"""Silêncio virando "e-mail, e-mail, e-mail...": o modelo dá no_speech_prob 0, então o laço passaria
pelo filtro comum. Ele cai pela compressão alta junto com fala rápida demais ou palavra repetida."""

import unittest
from types import SimpleNamespace as S
from voz_local import quality


def seg(text, start=0.0, end=1.5, compression=2.9, logprob=-0.53, no_speech=0.0):
    return S(
        text=text,
        start=start,
        end=end,
        avg_logprob=logprob,
        no_speech_prob=no_speech,
        compression_ratio=compression,
    )


class RepeticaoTests(unittest.TestCase):
    def test_email_repetido_em_silencio_cai(self):
        self.assertTrue(quality.suspicious(seg('e-mail, e-mail, e-mail, e-mail, e-mail, e-mail, e-mail,')))

    def test_rajada_impossivel_de_falar_cai(self):
        # 18 palavras em 0,77 s são 23 por segundo: ninguém fala assim.
        texto = 'a reunião de hoje vai ser sobre a lista de compras da padaria e o orçamento do mês que vem'
        self.assertTrue(quality.suspicious(seg(texto, end=0.77, compression=3.74, logprob=-0.41)))

    def test_fala_normal_com_compressao_baixa_fica(self):
        self.assertFalse(
            quality.suspicious(seg('Manda o relatório do cliente amanhã cedo.', end=2.5, compression=1.1))
        )

    def test_repeticao_curta_de_verdade_fica(self):
        self.assertFalse(
            quality.suspicious(seg('Não, não, não, não.', end=1.4, compression=2.6, logprob=-0.3))
        )

    def test_fala_rapida_sem_laco_fica(self):
        texto = 'confere o pedido da padaria e me avisa do resultado'
        self.assertFalse(quality.suspicious(seg(texto, end=2.6, compression=1.3, logprob=-0.25)))

    def test_compressao_alta_em_fala_longa_e_lenta_fica(self):
        texto = ' '.join(['vamos fechar a proposta com o cliente hoje'] * 3)
        self.assertFalse(quality.suspicious(seg(texto, end=12.0, compression=2.7, logprob=-0.2)))

    def test_keep_derruba_so_o_laco(self):
        kept, dropped = quality.keep(
            [
                seg('Bom dia, tudo certo?', end=1.4, compression=1.0),
                seg('e-mail, e-mail, e-mail, e-mail, e-mail, e-mail,', start=1.4, end=2.0),
            ]
        )
        self.assertEqual(dropped, 1)
        self.assertEqual(kept[0].text, 'Bom dia, tudo certo?')


if __name__ == '__main__':
    unittest.main()
