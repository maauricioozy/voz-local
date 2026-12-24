"""Oito indicadores vetoriais de voz, com movimento contido e sem recursos externos.

``rect`` contém apenas o desenho; a cápsula, os estados finais e o relógio são
responsabilidade do overlay. Formas alongadas acompanham o eixo maior do retângulo
por rotação, sem deformar traços. O modo reduzido independe de fase e espectro.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from .hud_catalog import JADE


_STYLES = frozenset(('linha', 'perola', 'seda', 'matriz', 'foco', 'duna', 'respiro', 'fluxo'))
_TAU = 2.0 * math.pi


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return low
    return min(high, max(low, value)) if math.isfinite(value) else low


def _alpha(color: QColor, opacity: float) -> QColor:
    result = QColor(color)
    result.setAlphaF(_clamp(opacity) * color.alphaF())
    return result


def _mix(first: QColor, second: QColor, amount: float) -> QColor:
    amount = _clamp(amount)
    a, b = first.getRgbF(), second.getRgbF()
    return QColor.fromRgbF(*(x + (y - x) * amount for x, y in zip(a, b)))


def _readable(color: QColor, minimum: float) -> QColor:
    """Mantém a cor escolhida legível, inclusive para uma paleta quase preta."""
    r, g, b, _ = color.getRgbF()
    brightness = 0.2126 * r + 0.7152 * g + 0.0722 * b
    if brightness >= minimum:
        return QColor(color)
    white = QColor.fromRgbF(1, 1, 1, color.alphaF())
    return _mix(color, white, (minimum - brightness) / (1.0 - brightness))


def _colors(palette: dict) -> tuple[QColor, QColor, QColor]:
    accent = QColor(palette.get('accent', JADE['accent']))
    if not accent.isValid():
        accent = QColor(JADE['accent'])
    light = QColor(palette.get('light', accent.lighter(150)))
    strong = QColor(palette.get('strong', accent.darker(145)))
    if not light.isValid():
        light = accent.lighter(150)
    if not strong.isValid():
        strong = accent.darker(145)
    return _readable(accent, 0.28), _readable(light, 0.50), strong


def _curve(points: list[QPointF]) -> QPainterPath:
    """Interpola poucos pontos em Béziers contínuas, sem quinas na silhueta."""
    path = QPainterPath(points[0])
    for i in range(len(points) - 1):
        previous = points[max(0, i - 1)]
        start, end = points[i], points[i + 1]
        following = points[min(len(points) - 1, i + 2)]
        path.cubicTo(start + (end - previous) / 6.0, end - (following - start) / 6.0, end)
    return path


def _points(span: float, ordinate, count: int = 33) -> list[QPointF]:
    return [QPointF((i / (count - 1) - 0.5) * span, ordinate(i / (count - 1))) for i in range(count)]


def _stroke(painter: QPainter, path: QPainterPath, brush, width: float) -> None:
    pen = QPen()
    pen.setBrush(QBrush(brush))
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)


def _fade(
    span: float, color: QColor, opacity: float, light: QColor | None = None, focus: float = 0.5
) -> QLinearGradient:
    """Pontas desaparecem gradualmente; a luz nunca vira um ponto solto."""
    gradient = QLinearGradient(-span / 2, 0, span / 2, 0)
    gradient.setColorAt(0, _alpha(color, 0))
    gradient.setColorAt(0.12, _alpha(color, opacity * 0.64))
    gradient.setColorAt(_clamp(focus, 0.25, 0.75), _alpha(light or color, opacity))
    gradient.setColorAt(0.88, _alpha(color, opacity * 0.64))
    gradient.setColorAt(1, _alpha(color, 0))
    return gradient


def _surface(upper: list[QPointF], lower: list[QPointF]) -> QPainterPath:
    path = _curve(upper)
    path.connectPath(_curve(list(reversed(lower))))
    path.closeSubpath()
    return path


def _line(
    p: QPainter,
    length: float,
    cross: float,
    accent: QColor,
    light: QColor,
    strong: QColor,
    voice: float,
    t: float,
    activity: float,
) -> None:
    span = length * 0.94
    amplitude = cross * (0.018 + 0.225 * voice)
    drift = t * 0.92

    def wave(u: float) -> float:
        envelope = math.sin(math.pi * u) ** 1.35
        return amplitude * math.sin(_TAU * u - drift) * envelope

    def upper(u: float) -> float:
        envelope = math.sin(math.pi * u) ** 1.35
        listening = wave(u) - cross * 0.020 * envelope
        # Ao processar, a geometria se estabiliza em dois arcos. Só a luz passeia.
        processing = -cross * 0.071 * envelope
        return listening * (1 - activity) + processing * activity

    def lower(u: float) -> float:
        envelope = math.sin(math.pi * u) ** 1.35
        listening = -wave(u) * 0.58 + cross * 0.045 * envelope
        processing = cross * 0.071 * envelope
        return listening * (1 - activity) + processing * activity

    focus = 0.5 + 0.23 * math.sin(t * 0.80) * activity
    _stroke(
        p, _curve(_points(span, lower)), _fade(span, accent, 0.40, light, 1 - focus), max(0.65, cross * 0.026)
    )
    _stroke(
        p, _curve(_points(span, upper)), _fade(span, accent, 0.94, light, focus), max(0.85, cross * 0.044)
    )


def _pearl(
    p: QPainter,
    length: float,
    cross: float,
    accent: QColor,
    light: QColor,
    strong: QColor,
    voice: float,
    t: float,
    activity: float,
) -> None:
    diameter = min(length, cross)
    # A respiração completa fica abaixo de 8%, mesmo na intensidade máxima.
    breathing = 0.012 * (0.5 + 0.5 * math.sin(t * 0.90)) * (1 - activity)
    radius = diameter * 0.355 * (1 + 0.056 * voice * (1 - activity) + breathing)
    circle = QPainterPath()
    circle.addEllipse(QPointF(0, 0), radius, radius)

    # Luz interna acetinada: não há halo, órbita ou anel externo.
    fx = -0.32 + 0.17 * activity * math.sin(t * 0.82)
    fy = -0.34 + 0.10 * activity * math.sin(t * 0.82 + 0.8)
    base = QRadialGradient(QPointF(radius * fx, radius * fy), radius * 1.58)
    base.setColorAt(0, _mix(light, QColor('#FFFFFF'), 0.10))
    base.setColorAt(0.25, _mix(accent, light, 0.63))
    base.setColorAt(0.53, accent)
    base.setColorAt(0.83, strong)
    base.setColorAt(1, strong.darker(132))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(base)
    p.drawPath(circle)

    p.save()
    try:
        p.setClipPath(circle, Qt.ClipOperation.IntersectClip)
        sheen_center = QPointF(radius * (fx - 0.03), radius * (fy - 0.04))
        sheen = QRadialGradient(sheen_center, radius * 0.94)
        sheen.setColorAt(0, _alpha(_mix(light, QColor('#FFFFFF'), 0.33), 0.30))
        sheen.setColorAt(0.47, _alpha(light, 0.09))
        sheen.setColorAt(1, _alpha(light, 0))
        p.setBrush(sheen)
        p.drawEllipse(sheen_center, radius * 0.94, radius * 0.94)

        reflection_center = QPointF(radius * 0.20, radius * 0.65)
        reflection = QRadialGradient(reflection_center, radius * 0.92)
        reflection.setColorAt(0, _alpha(light, 0.13))
        reflection.setColorAt(1, _alpha(light, 0))
        p.setBrush(reflection)
        p.drawEllipse(reflection_center, radius * 0.92, radius * 0.92)
    finally:
        p.restore()


def _silk(
    p: QPainter,
    length: float,
    cross: float,
    accent: QColor,
    light: QColor,
    strong: QColor,
    voice: float,
    t: float,
    activity: float,
) -> None:
    span = length * 0.94
    amplitude = cross * ((0.035 + 0.18 * voice) * (1 - activity) + 0.135 * activity)
    thickness = cross * ((0.026 + 0.049 * voice) * (1 - activity) + 0.064 * activity)
    drift = t * 0.72

    for layer in (0, 1):
        back = layer == 0

        def center(u: float) -> float:
            envelope = math.sin(math.pi * u) ** 1.4
            bend = math.sin(_TAU * u - drift + (1.0 if back else -0.20))
            offset = cross * (0.064 if back else -0.020) * envelope
            return amplitude * bend * envelope * (0.74 if back else 1.0) + offset

        def half_width(u: float) -> float:
            return thickness * math.sin(math.pi * u) ** 1.35 * (0.82 if back else 1.0)

        upper = _points(span, lambda u: center(u) - half_width(u))
        lower = _points(span, lambda u: center(u) + half_width(u))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(
            _fade(span, strong if back else accent, 0.43 if back else 0.76, accent if back else light, 0.47)
        )
        p.drawPath(_surface(upper, lower))
        # Uma única costura de luz preserva a leitura da fita em tamanhos pequenos.
        _stroke(
            p,
            _curve(upper),
            _fade(span, accent, 0.24 if back else 0.48, light),
            max(0.55, cross * (0.017 if back else 0.023)),
        )


def _spectrum(bands, columns: int = 5) -> list[float]:
    if bands is None:
        return [0.0] * columns
    try:
        values = [_clamp(value) for value in bands]
    except TypeError:
        return [0.0] * columns
    if not values:
        return [0.0] * columns
    result = []
    count = len(values)
    for column in range(columns):
        start = min(count - 1, int(column * count / columns))
        end = max(start + 1, min(count, int((column + 1) * count / columns)))
        neighborhood = values[start:end]
        result.append(sum(neighborhood) / len(neighborhood))
    return result


def _matrix(
    p: QPainter,
    length: float,
    cross: float,
    accent: QColor,
    light: QColor,
    strong: QColor,
    voice: float,
    t: float,
    activity: float,
    bands,
) -> None:
    values = _spectrum(bands)
    x_step = length * 0.174
    y_step = cross * 0.245
    radius = min(cross * 0.067, length * 0.026)
    sweep = 2 + 1.80 * math.sin(t * 0.72)
    p.setPen(Qt.PenStyle.NoPen)

    for column in range(5):
        # A média de cada faixa evita tremulação de uma única frequência.
        audio = _clamp(0.58 * values[column] + 0.42 * voice)
        wash = math.exp(-0.5 * ((column - sweep) / 1.30) ** 2)
        for row in range(3):
            row_weight = 1.0 if row == 1 else 0.72
            listening = 0.25 + 0.70 * audio * row_weight
            processing = 0.28 + 0.60 * wash * row_weight
            opacity = listening * (1 - activity) + processing * activity
            color = _mix(accent, light, (0.10 + 0.20 * audio) * (1 - activity) + 0.20 * activity)
            p.setBrush(_alpha(color, opacity))
            # Tamanho e espaçamento constantes; a informação está na opacidade.
            p.drawEllipse(QPointF((column - 2) * x_step, (row - 1) * y_step), radius, radius)


def _focus(
    p: QPainter,
    length: float,
    cross: float,
    accent: QColor,
    light: QColor,
    strong: QColor,
    voice: float,
    t: float,
    activity: float,
) -> None:
    diameter = min(length, cross)
    settle = 0.028 * (0.5 - 0.5 * math.cos(t * 0.88)) * activity
    extent = diameter * 0.302 * (1 + 0.036 * voice * (1 - activity) + settle)
    arm = diameter * 0.146
    corner = diameter * 0.063
    stroke = max(0.85, diameter * 0.029)
    bracket = QPainterPath(QPointF(-extent, -extent + arm))
    bracket.lineTo(-extent, -extent + corner)
    bracket.quadTo(-extent, -extent, -extent + corner, -extent)
    bracket.lineTo(-extent + arm, -extent)

    p.save()
    try:
        for index in range(4):
            # Pares opostos compartilham luz; o conjunto conserva sua simetria.
            paired_light = 0.12 * math.sin(t * 0.88) * (1 if index % 2 == 0 else -1)
            opacity = (0.72 + 0.15 * voice) * (1 - activity) + (0.79 + paired_light) * activity
            _stroke(p, bracket, _alpha(accent, opacity), stroke)
            p.rotate(90)
    finally:
        p.restore()

    radius = diameter * 0.034
    width = radius * 2 * (1 + 1.40 * activity)
    core = QRectF(-width / 2, -radius, width, 2 * radius)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_alpha(_mix(accent, light, 0.76), 0.94))
    p.drawRoundedRect(core, radius, radius)


def _dune(
    p: QPainter,
    length: float,
    cross: float,
    accent: QColor,
    light: QColor,
    strong: QColor,
    voice: float,
    t: float,
    activity: float,
) -> None:
    span = length * 0.94
    amplitude = cross * ((0.255 + 0.23 * voice) * (1 - activity) + 0.397 * activity)
    displacement = (0.018 * voice * (1 - activity) + 0.060 * activity) * math.sin(t * 0.60)

    for layer in (0, 1):
        back = layer == 0
        baseline = cross * (0.225 if back else 0.165)

        def ridge(u: float) -> float:
            envelope = math.sin(math.pi * u) ** 1.35
            if back:
                shape = 0.86 * math.exp(-(((u - 0.60 + displacement * 0.65) / 0.29) ** 2))
                height = amplitude * 0.91
            else:
                shape = 0.86 * math.exp(-(((u - 0.33 - displacement) / 0.27) ** 2)) + 0.57 * math.exp(
                    -(((u - 0.72 + displacement * 0.45) / 0.22) ** 2)
                )
                height = amplitude
            return baseline - height * envelope * shape

        upper = _points(span, ridge)
        path = _curve(upper)
        path.lineTo(span / 2, baseline)
        path.lineTo(-span / 2, baseline)
        path.closeSubpath()
        fill = QLinearGradient(0, -cross * 0.32, 0, baseline)
        fill.setColorAt(0, _alpha(light if not back else accent, 0.54 if not back else 0.24))
        fill.setColorAt(0.58, _alpha(accent if not back else strong, 0.64 if not back else 0.29))
        fill.setColorAt(1, _alpha(strong, 0.09 if not back else 0.07))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPath(path)
        _stroke(
            p,
            _curve(upper),
            _fade(span, accent, 0.80 if not back else 0.24, light),
            max(0.65, cross * (0.029 if not back else 0.018)),
        )


def _respiro(
    p: QPainter,
    length: float,
    cross: float,
    accent: QColor,
    light: QColor,
    strong: QColor,
    voice: float,
    t: float,
    activity: float,
) -> None:
    """Nove barras em sino: respiram em onda parada e crescem com a voz.

    Processando, as barras baixam e uma faixa de luz percorre o conjunto.
    """
    count = 9
    step = length * 0.105
    width = max(1.2, min(step * 0.52, cross * 0.16))
    floor = max(width, cross * 0.10)
    reach = cross * 0.86
    center = (count - 1) / 2
    scan = (t * 0.85) % 1.0 * (count + 3) - 1.5
    p.setPen(Qt.PenStyle.NoPen)
    for index in range(count):
        spread = (index - center) / center
        bell = 1.0 - 0.62 * spread * spread
        # Onda que viaja da esquerda para a direita; some quando a voz domina.
        breath = 0.5 + 0.5 * math.sin(t * 2.3 - index * 0.74)
        listening = floor + (reach - floor) * bell * (0.16 + 0.70 * voice + 0.14 * breath * (1 - voice))
        glow = math.exp(-0.5 * ((index - scan) / 0.95) ** 2)
        processing = floor + (reach - floor) * bell * (0.18 + 0.20 * glow)
        height = listening * (1 - activity) + processing * activity
        shade = _mix(accent, light, (0.12 + 0.55 * voice * bell) * (1 - activity) + 0.55 * glow * activity)
        opacity = (0.52 + 0.44 * voice * bell + 0.10 * breath) * (1 - activity) + (
            0.50 + 0.45 * glow
        ) * activity
        p.setBrush(_alpha(shade, opacity))
        x = (index - center) * step
        p.drawRoundedRect(QRectF(x - width / 2, -height / 2, width, height), width / 2, width / 2)


# Multiplicador da ondulação ao longo de 1 s (tempo, fator): sobe, passa do ponto e assenta.
_RIPPLE = ((0.0, 1.0), (0.2, 1.2), (0.4, 1.5), (0.8, 1.1), (0.9, 1.3), (1.0, 1.0))


def _ripple(x: float) -> float:
    x %= 1.0
    for (a, va), (b, vb) in zip(_RIPPLE, _RIPPLE[1:]):
        if x <= b:
            u = (x - a) / (b - a) if b > a else 0.0
            return va + (vb - va) * u * u * (3 - 2 * u)
    return 1.0


# Onze hastes: a do meio cai no centro e a hélice abre igual para os dois lados.
_FLUXO_COUNT = 11
# Em silêncio só a luz respira, igual em todos os pontos. Zero deixa a escuta imóvel.
_FLUXO_BREATH = 0.05


def _fluxo_grid(p: QPainter, length: float, cross: float) -> tuple[float, float, float, float]:
    """Passo, espessura e centro encaixados nos pixels físicos: sem isso a haste fina borra."""
    step = min(length * 0.066, cross * 0.235)
    thick = step * 0.46
    matrix = p.deviceTransform()
    if abs(matrix.m11()) >= abs(matrix.m12()):
        along, across, start, axis = matrix.m11(), matrix.m22(), matrix.dx(), matrix.dy()
    else:
        along, across, start, axis = matrix.m12(), matrix.m21(), matrix.dy(), matrix.dx()
    scale = abs(along)
    if scale < 1e-6 or abs(across) < 1e-6:
        return step, thick, 0.0, 0.0
    wide = max(1, math.floor(thick * scale + 0.5))
    pitch = max(wide + 1, math.floor(step * scale + 0.5))
    if pitch * (_FLUXO_COUNT - 1) + wide > length * scale:
        return step, thick, 0.0, 0.0
    x = (math.floor(start - wide / 2 + 0.5) + wide / 2 - start) / along
    y = (math.floor(axis - wide / 2 + 0.5) + wide / 2 - axis) / across
    return pitch / scale, wide / scale, x, y


def _fluxo(
    p: QPainter,
    length: float,
    cross: float,
    accent: QColor,
    light: QColor,
    strong: QColor,
    voice: float,
    t: float,
    activity: float,
    bands,
) -> None:
    """Hastes de luz que a voz estica e o processamento trança numa hélice.

    Na escuta, o volume dá a altura e o espectro do microfone dá o recorte, sem onda
    fabricada: em silêncio ficam pontos parados. Ao processar, o corpo das hastes se apaga
    e as pontas acesas viram duas fitas que giram em torno do eixo, claras na frente e
    discretas atrás.
    """
    step, thick, left, middle = _fluxo_grid(p, length, cross)
    center = _FLUXO_COUNT // 2
    # Zona morta curta: o chiado do microfone aberto não pode parecer fala.
    energy = _clamp((voice - 0.025) / 0.975) ** 0.82
    lit = _clamp(energy * 1.7)
    values = _spectrum(bands, _FLUXO_COUNT)
    peak = max(values) + 0.06
    bright = _mix(light, QColor('#FFFFFF'), 0.35)
    breath = _FLUXO_BREATH * (0.5 - 0.5 * math.cos(t * 1.6)) * (1 - lit)
    body = _alpha(accent, (0.56 + 0.44 * lit + breath) * (1 - activity) + 0.16 * activity)
    p.setPen(Qt.PenStyle.NoPen)
    for index in range(_FLUXO_COUNT):
        offset = index - center
        spread = offset / center
        # Graves no meio; as faixas seguintes alternam entre os lados, sem espelho perfeito.
        rank = 2 * offset - 1 if offset > 0 else -2 * offset
        share = (values[rank] + 0.06) / peak
        voiced = (cross * 0.84 - thick) * math.cos(1.25 * spread) * energy * (0.22 + 0.78 * share)
        angle = t * 3.9 - offset * math.pi / 5
        depth = math.sin(angle)
        helix = cross * 0.30 * (1 - 0.38 * spread * spread) * math.cos(angle)
        # Meia distância entre as pontas; o sinal troca quando a fita vira de lado.
        reach = voiced / 2 * (1 - activity) + helix * activity
        half = abs(reach) + thick / 2
        x = left + offset * step
        p.setBrush(body)
        p.drawRoundedRect(QRectF(x - thick / 2, middle - half, thick, 2 * half), thick / 2, thick / 2)

        glint = 0.95 * _clamp(voiced / (cross * 0.30)) * (1 - activity)
        # A ponta de trás vem primeiro, para a da frente cobri-la no cruzamento.
        for side in (1, -1) if depth < 0 else (-1, 1):
            near = 0.5 + 0.5 * side * depth
            opacity = glint + (0.34 + 0.66 * near) * activity
            if opacity < 0.01:
                continue
            radius = thick / 2 * (1 + 0.20 * side * depth * activity)
            p.setBrush(_alpha(_mix(accent, bright, 1 - activity * (1 - near)), opacity))
            p.drawEllipse(QPointF(x, middle + side * reach), radius, radius)


def paint_motion_style(
    painter: QPainter,
    *,
    style: str,
    rect: QRectF,
    palette: dict,
    level: float,
    bands,
    phase: float,
    activity: float,
    intensity: float = 1.0,
    reduced: bool = False,
) -> None:
    """Pinta um modelo em ``rect``; ``phase`` é contínua e medida em segundos.

    ``level`` e ``bands`` já vêm suavizados do capturador. ``activity`` é a
    transição de escuta (0) para processamento (1), portanto nenhum desenho muda
    de relógio ao trocar de estado. Intensidade altera a resposta ao áudio, não
    acelera o movimento. Com movimento reduzido, fase, volume e bandas não
    animam; os dois estados continuam distintos por sua forma e luminosidade.

    Retângulos de 90×30 funcionam para linha, seda e duna; 76×34 para matriz e
    58×58 para pérola e foco. Todas as dimensões escalam a partir do retângulo.
    """
    if style not in _STYLES:
        return
    width, height = rect.width(), rect.height()
    if not all(math.isfinite(value) for value in (width, height, rect.x(), rect.y())):
        return
    if width <= 0 or height <= 0:
        return

    activity = _clamp(activity)
    intensity = _clamp(intensity, 0.0, 1.65)
    voice = _clamp(_clamp(level) * intensity)
    try:
        phase = float(phase)
    except (TypeError, ValueError, OverflowError):
        phase = 0.0
    if not math.isfinite(phase):
        phase = 0.0
    if reduced:
        phase = 0.0
        voice = 0.24
        bands = (0.24,) * 5

    accent, light, strong = _colors(palette)
    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.translate(rect.center())
        if style in ('linha', 'seda', 'matriz', 'duna', 'respiro', 'fluxo') and height > width:
            painter.rotate(-90)
            length, cross = height, width
        else:
            length, cross = width, height

        arguments = (painter, length, cross, accent, light, strong, voice, phase, activity)
        if style == 'linha':
            _line(*arguments)
        elif style == 'perola':
            _pearl(*arguments)
        elif style == 'seda':
            _silk(*arguments)
        elif style == 'matriz':
            _matrix(*arguments, bands)
        elif style == 'foco':
            _focus(*arguments)
        elif style == 'duna':
            _dune(*arguments)
        elif style == 'respiro':
            _respiro(*arguments)
        elif style == 'fluxo':
            _fluxo(*arguments, bands)
    finally:
        painter.restore()
