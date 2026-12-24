"""Barrinha da borda segue a aparência do HUD: cor da paleta e miniatura do modelo escolhido."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
from voz_local.indicator import EdgeIndicator
from voz_local.overlay import VoiceOverlay, PALETTES, STYLES, WIDTH, HEIGHT, resolve_palette
from test_janela import JanelaBase


def render(bar):
    img = QImage(bar.size(), QImage.Format.Format_ARGB32)
    img.fill(0)
    bar.render(img)
    return img


def near(img, color, tol=40):
    """Quantos pixels opacos têm a cor pedida (com tolerância)."""
    c = QColor(color)
    n = 0
    for y in range(img.height()):
        for x in range(img.width()):
            px = img.pixelColor(x, y)
            if (
                px.alpha() > 150
                and abs(px.red() - c.red()) + abs(px.green() - c.green()) + abs(px.blue() - c.blue()) < tol
            ):
                n += 1
    return n


class IndicatorLookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, side='left', hover=1.0):
        # hover 1 = cápsula aberta com o símbolo; 0 = pílula de repouso, sem símbolo.
        bar = EdgeIndicator(side, 0.5)
        bar.hover = hover
        self.addCleanup(bar.close)
        self.addCleanup(bar.timer.stop)
        return bar

    def test_repouso_e_pilula_fina_translucida_sem_simbolo(self):
        bar = self.make(hover=0.0)
        bar.configure(style='reator', colors=PALETTES['ciano'])
        img = render(bar)
        r = bar.bar_rect()
        self.assertEqual((r.width(), r.height()), (8.0, 40.0))
        mid = img.pixelColor(round(r.center().x()), round(r.center().y()))
        self.assertLess(mid.red() + mid.green() + mid.blue(), 40)
        self.assertTrue(100 <= mid.alpha() <= 160)
        self.assertEqual(near(img, '#2EC8F0', tol=60), 0)  # contorno tingido e translúcido, sem símbolo aceso

    def test_hover_abre_em_capsula(self):
        bar = self.make(hover=1.0)
        r = bar.bar_rect()
        self.assertEqual((r.width(), r.height()), (30.0, 50.0))
        self.assertLessEqual(r.right(), bar.width())
        self.assertGreaterEqual(r.top(), 0)

    def test_cor_da_paleta_escolhida(self):
        bar = self.make()
        bar.configure(style='reator', colors=PALETTES['ciano'])
        img = render(bar)
        self.assertGreater(near(img, '#2EC8F0', tol=120), 6)
        self.assertEqual(near(img, '#5FD6BD'), 0)

    def test_cor_personalizada_e_visual_grafite(self):
        self.assertEqual(resolve_palette('custom', '#123456', 'classico')['accent'].name(), '#123456')
        self.assertEqual(resolve_palette('ciano', '#123456', 'grafite')['accent'].name(), '#5fd6bd')
        self.assertEqual(resolve_palette('verde', '', 'classico')['accent'].name(), '#2ee59d')

    def test_cada_modelo_tem_miniatura_propria(self):
        images = {}
        for style in STYLES:
            bar = self.make()
            bar.configure(style=style, colors=PALETTES['ciano'])
            images[style] = render(bar)
            self.assertGreater(near(images[style], '#2EC8F0', tol=120), 3, style)
        names = list(images)
        for i, a in enumerate(names):
            for b in names[i + 1 :]:
                self.assertNotEqual(images[a], images[b], f'{a} e {b} desenham igual')

    def test_miniatura_cabe_na_janela_nas_tres_bordas(self):
        for side in ('left', 'right', 'bottom'):
            bar = self.make(side)
            bar.configure(style='reator', colors=PALETTES['ciano'])
            img = render(bar)
            self.assertGreater(near(img, '#2EC8F0', tol=120), 10, side)

    def test_primeiro_quadro_do_hud_na_barrinha_usa_a_mesma_cor(self):
        o = VoiceOverlay(clock=lambda: 10.0, show_live_text=False)
        self.addCleanup(o.close)
        o.embedded = True
        o.configure(position='indicador', size='pequeno', style='ondas', palette='ciano', visual='classico')
        o.set_state('listening')
        o.freeze_frame(0, 0.4, 1)
        img = QImage(WIDTH, HEIGHT, QImage.Format.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        o._paint(p)
        p.end()
        o.timer.stop()
        r = o.dock_rect(0)
        # Contorno da pílula de repouso tingido de ciano (mais azul do que verde), nunca de jade.
        contorno = [
            cor
            for y in range(int(r.top()), int(r.bottom()))
            for x in range(int(r.left()), int(r.right()))
            if (cor := img.pixelColor(x, y)).alpha() > 80 and cor.blue() > 150 and cor.red() < 120
        ]
        self.assertGreater(len(contorno), 3)
        self.assertTrue(all(cor.blue() > cor.green() for cor in contorno))


class WindowIndicatorTests(JanelaBase):
    def setUp(self):
        super().setUp(
            hud_position='indicador',
            hud_style='reator',
            orb_palette='ciano',
            visual_tema='classico',
            indicator_side='left',
            show_live_text=False,
        )

    def look(self):
        return self.w.indicator.style_name, self.w.indicator.palette['accent'].name()

    def test_barrinha_nasce_com_a_aparencia_aplicada(self):
        self.assertEqual(self.look(), ('reator', '#2ec8f0'))

    def test_previa_ao_escolher_e_volta_ao_descartar(self):
        self.w.hud_style.setCurrentIndex(self.w.hud_style.findData('respiro'))
        self.w.hud_color.setCurrentIndex(self.w.hud_color.findData('verde'))
        self.assertEqual(self.look(), ('respiro', '#2ee59d'))
        self.w.discard_appearance()
        self.assertEqual(self.look(), ('reator', '#2ec8f0'))

    def test_aplicar_mantem_e_esconder_sem_aplicar_volta(self):
        self.w.show()
        self.w.hud_color.setCurrentIndex(self.w.hud_color.findData('roxo'))
        self.w.apply_appearance()
        self.assertEqual(self.look(), ('reator', '#9b6bff'))
        self.w.hud_style.setCurrentIndex(self.w.hud_style.findData('foco'))
        self.assertEqual(self.look(), ('foco', '#9b6bff'))
        self.w.hide()
        self.assertEqual(self.look(), ('reator', '#9b6bff'))
        self.w.show()
        self.assertEqual(self.look(), ('foco', '#9b6bff'))

    def test_visual_grafite_pinta_jade(self):
        self.w.hud_visual.setCurrentIndex(self.w.hud_visual.findData('grafite'))
        self.assertEqual(self.look(), ('reator', '#5fd6bd'))


if __name__ == '__main__':
    unittest.main()
