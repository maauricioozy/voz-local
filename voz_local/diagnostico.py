"""Confere o motor de voz sem abrir a janela e sem usar o microfone.

    python -m voz_local.diagnostico                  carrega o modelo e mede o tempo
    python -m voz_local.diagnostico --wav fala.wav   também transcreve o arquivo

O instalador usa este arquivo para saber se a placa NVIDIA funciona antes de trocar a versão instalada.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
from pathlib import Path
import sys
import time

from . import modelos
from .core import Settings


def conferir(settings: Settings, wav: Path | None = None) -> dict:
    from .audio import read_wav
    from .engines import EngineRunner

    motor = EngineRunner()
    dados = {
        'modelo': modelos.nome_do_modelo(settings.model_path),
        'device': settings.device,
        'aviso': settings.aviso_modelo,
    }
    try:
        resposta = motor.run(None, settings, warm=True)
        if resposta.get('error'):
            return dados | {'ok': False, 'erro': resposta['error']}
        dados['carregar_s'] = round(resposta['seconds'], 2)
        if wav:
            audio = read_wav(wav)
            inicio = time.perf_counter()
            resposta = motor.run(audio, settings)
            if resposta.get('error'):
                return dados | {'ok': False, 'erro': resposta['error']}
            dados['transcrever_s'] = round(time.perf_counter() - inicio, 2)
            dados['audio_s'] = round(len(audio) / 16000, 2)
            dados['texto'] = resposta.get('text', '')
        return dados | {'ok': True}
    finally:
        motor.close()


def main() -> int:
    parser = argparse.ArgumentParser(prog='voz_local.diagnostico', description=__doc__.split('\n')[0])
    parser.add_argument('--wav', type=Path, help='WAV para transcrever')
    parser.add_argument(
        '--modo', choices=[m for m in modelos.MODOS if m != 'manual'], help='ignora a configuração salva'
    )
    parser.add_argument('--json', type=Path, help='grava o resultado neste arquivo')
    args = parser.parse_args()
    dados = conferir(Settings(modelo=args.modo) if args.modo else Settings.load(), args.wav)
    if args.json:
        args.json.write_text(json.dumps(dados, ensure_ascii=False), encoding='utf-8')
    else:
        sys.stdout.reconfigure(encoding='utf-8')
        print(json.dumps(dados, ensure_ascii=False, indent=2))
    return 0 if dados['ok'] else 1


if __name__ == '__main__':
    multiprocessing.freeze_support()
    raise SystemExit(main())
