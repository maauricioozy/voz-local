"""Catálogo de modelos e a cor do app, compartilhados entre configurações e desenho, sem importar Qt."""

# O jade do ícone, em três tons. É a cor padrão do HUD e da barrinha. O destaque é o tom claro,
# porque os dois são escuros.
JADE = {'accent': '#5FD6BD', 'light': '#B5F0E3', 'strong': '#0F7B6C'}

STYLES = {
    'reator': 'Reator (anéis e centro)',
    'minimal': 'Anel minimalista',
    'ondas': 'Ondas em barra',
    'linha': 'Linha fluida',
    'perola': 'Pérola',
    'seda': 'Fita de seda',
    'matriz': 'Matriz suave',
    'foco': 'Foco',
    'duna': 'Duna',
    'respiro': 'Respiro (barras em sino)',
    'fluxo': 'Fluxo (onda de voz)',
}

MOTION_STYLES = ('linha', 'perola', 'seda', 'matriz', 'foco', 'duna', 'respiro', 'fluxo')

# Largura e altura lógicas a 100%; o tamanho escolhido pelo usuário é aplicado uma vez.
STAGE_SIZES = {
    'linha': (236, 72),
    'perola': (128, 128),
    'seda': (224, 82),
    'matriz': (154, 86),
    'foco': (120, 120),
    'duna': (218, 82),
    'respiro': (176, 70),
    'fluxo': (120, 44),
}
DOCK_SIZES = {
    'linha': (58, 178),
    'perola': (112, 112),
    'seda': (70, 184),
    'matriz': (68, 130),
    'foco': (108, 108),
    'duna': (68, 180),
    'respiro': (68, 164),
    # Cápsula curta: 30x73 px no tamanho pequeno.
    'fluxo': (44, 104),
}

STYLE_DESCRIPTIONS = {
    'linha': 'Um traço contínuo acompanha a voz com curvas suaves.',
    'perola': 'Uma esfera acetinada respira com movimentos discretos.',
    'seda': 'Duas fitas delicadas se movimentam em camadas.',
    'matriz': 'Pontos regulares respondem à voz pela intensidade da luz.',
    'foco': 'Quatro cantos arredondados se abrem levemente com a fala.',
    'duna': 'Um relevo orgânico cresce e recua suavemente.',
    'respiro': 'Nove barras em sino respiram em onda e crescem com a fala.',
    'fluxo': 'A onda acompanha a voz, repousa nas pausas e muda de ritmo enquanto o texto fica pronto.',
}
