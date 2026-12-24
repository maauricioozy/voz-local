"""Reconhecimento de fala em um processo próprio, sem baixar nada e sem serviço remoto."""

from __future__ import annotations
import dataclasses
import gc
import json
import multiprocessing as mp
import os
from pathlib import Path
import threading
import time
import numpy as np
from .core import Settings, hint, install_offline_guard
from .audio import boost_quiet
from . import modelos, quality


class Cancelled(Exception):
    pass


_DLL_HANDLES: list = []


def prepare_cuda() -> None:
    """Deixa as bibliotecas da NVIDIA à vista deste processo, sem mexer no PATH do Windows."""
    if os.name != 'nt':
        return
    folders = modelos.pastas_cuda()
    for folder in folders:
        _DLL_HANDLES.append(os.add_dll_directory(str(folder)))
    os.environ['PATH'] = os.pathsep.join([str(p) for p in folders] + [os.environ.get('PATH', '')])
    import ctypes

    # A placa só pede estas duas na primeira conta. Carregadas agora, a falta delas aparece já na abertura.
    for name in ('cublasLt64_12.dll', 'cublas64_12.dll'):
        for folder in folders:
            if (folder / name).is_file():
                _DLL_HANDLES.append(ctypes.WinDLL(str(folder / name)))
                break


def tipo_na_placa(compute_type):
    """Placa mais antiga não faz conta rápida em 16 bits e recusaria o modelo: usa 8 bits."""
    if compute_type != 'float16':
        return compute_type
    import ctranslate2

    try:
        tipos = ctranslate2.get_supported_compute_types('cuda')
    except RuntimeError:
        return compute_type  # sem placa: quem abre o modelo dá o erro certo
    return compute_type if compute_type in tipos else 'int8_float32'


def load_faster(path, device, compute_type, threads=4):
    if device == 'cuda':
        prepare_cuda()
        compute_type = tipo_na_placa(compute_type)
    from faster_whisper import WhisperModel

    return WhisperModel(
        str(path),
        device=device,
        compute_type=compute_type,
        cpu_threads=threads,
        num_workers=1,
        local_files_only=True,
    )


def split_on_pause(audio):
    """Dois trechos de fala separados, com margem para não cortar sílabas."""
    if len(audio) < 16000 * 1.2:
        return None
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    spans = get_speech_timestamps(
        audio,
        VadOptions(
            threshold=0.35, min_speech_duration_ms=130, min_silence_duration_ms=720, speech_pad_ms=180
        ),
    )
    if len(spans) >= 2:
        end, start = spans[-2]['end'], spans[-1]['start']
        if 0 < end < start < len(audio):
            return end, start
    return None


def _worker(connection, configuration: dict) -> None:
    install_offline_guard()
    settings = Settings(**configuration)
    settings.validate()
    model = None
    try:
        while True:
            item = connection.recv()
            if item['action'] == 'quit':
                break
            started = time.perf_counter()
            cold = model is None
            details = {}
            try:
                # A pista vem do pedido atual. Reuniões conservam a política de contexto anterior.
                prompt = item.get('prompt')
                prompt = hint(settings) if prompt is None else prompt
                path = Path(settings.model_path).expanduser()
                if not path.is_dir() or not (path / 'model.bin').is_file():
                    raise FileNotFoundError(
                        'Pasta local do modelo ausente ou incompleta. Rode o INSTALAR.cmd de novo: o aplicativo nunca baixa nada sozinho.'
                    )
                model_load_ms = 0
                if model is None:
                    load_started = time.perf_counter()
                    model = load_faster(path, settings.device, settings.compute_type, settings.threads)
                    model_load_ms = round((time.perf_counter() - load_started) * 1000)
                if item['action'] == 'warm':
                    # VAD não pode pular esta passagem: aquece encoder, decoder e kernels CUDA.
                    segments, _ = model.transcribe(
                        np.zeros(8000, dtype=np.float32),
                        language='pt' if settings.language == 'auto' else settings.language,
                        beam_size=1,
                        temperature=0.0,
                        condition_on_previous_text=False,
                        without_timestamps=True,
                        vad_filter=False,
                        max_new_tokens=1,
                    )
                    list(segments)
                    connection.send(
                        {
                            'ok': True,
                            'warm': True,
                            'seconds': time.perf_counter() - started,
                            'model_resident': model is not None,
                            'model_load_ms': model_load_ms,
                        }
                    )
                    continue
                audio = item['audio']
                partial = item['action'] == 'partial'
                # Prévia com a mesma busca do final: o texto muda menos quando o definitivo chega.
                options = {
                    'beam_size': settings.beam_size,
                    'temperature': 0.0,
                    'condition_on_previous_text': False,
                    'initial_prompt': prompt or None,
                    'vad_filter': not partial,
                }
                # Sem realimentar a transcrição, initial_prompt só chega à primeira janela.
                # hotwords reapresenta os mesmos tokens a cada 30 s, sem duplicá-los na primeira.
                if item['action'] in ('partial', 'transcribe') and prompt:
                    options.update(initial_prompt=None, hotwords=prompt)
                # Prévia com horário por segmento: é o que deixa cortar a janela num ponto já confirmado.
                if item['action'] == 'segments':
                    options['word_timestamps'] = True
                # Filtro de silêncio permissivo: corta menos fala baixa. Só no ditado: em reunião ele
                # junta a fala de duas pessoas no mesmo trecho e atrapalha a separação de quem falou.
                if item['action'] == 'transcribe':
                    options['vad_parameters'] = {
                        'threshold': item.get('limiar_vad', 0.35),
                        'min_silence_duration_ms': 1000,
                        'speech_pad_ms': 500,
                    }
                language_option = None if settings.language == 'auto' else settings.language
                if partial and item.get('phrases'):
                    split = split_on_pause(audio)
                    if split:
                        end, start = split
                        # Esta parte sai da janela uma única vez. A frase seguinte
                        # não herda as palavras da anterior como pista.
                        from .streaming import preview_text, cut_loop

                        left, _ = model.transcribe(
                            audio[:end],
                            language=language_option,
                            **dict(
                                options,
                                vad_filter=True,
                                vad_parameters={
                                    'threshold': 0.35,
                                    'min_silence_duration_ms': 1000,
                                    'speech_pad_ms': 500,
                                },
                            ),
                        )
                        kept, _ = quality.keep(list(left))
                        prefix = preview_text(' '.join(s.text.strip() for s in kept))
                        if prefix and cut_loop(prefix.split()) == prefix.split():
                            tail = ''
                            if len(audio) - start >= 9600:
                                right, _ = model.transcribe(
                                    audio[start:], language=language_option, **options
                                )
                                tail = preview_text(' '.join(s.text.strip() for s in right))
                            connection.send(
                                {
                                    'ok': True,
                                    'text': (prefix + ' ' + tail).strip(),
                                    'pause': (start / 16000, len(prefix.split())),
                                    'seconds': time.perf_counter() - started,
                                }
                            )
                            continue
                segments, info = model.transcribe(audio, language=language_option, **options)
                segments = list(segments)
                if item['action'] == 'segments':
                    segments, dropped = quality.keep(segments)
                    # Palavras com horário permitem trocar de falante dentro do mesmo segmento.
                    rows = [
                        (
                            round(s.start, 2),
                            round(s.end, 2),
                            s.text.strip(),
                            [(round(w.start, 2), round(w.end, 2), w.word) for w in (s.words or [])],
                            round(float(getattr(s, 'avg_logprob', 0.0) or 0.0), 3),
                        )
                        for s in segments
                        if s.text.strip()
                    ]
                    connection.send(
                        {
                            'ok': True,
                            'segments': rows,
                            'seconds': time.perf_counter() - started,
                            'cold': cold,
                            'dropped_segments': dropped,
                        }
                    )
                    continue
                if not partial:
                    segments, dropped = quality.keep(segments)
                    conf = quality.confidence(segments)
                    details = {'dropped_segments': dropped, **conf}
                    # Cascata: só o ditado inseguro paga uma segunda busca, maior e ainda determinística.
                    # Desligada por padrão: nos ensaios com fala sintética ela não baixou a taxa de erro.
                    # As métricas registram quando ela agiria, para a decisão ser revista com dados.
                    low = quality.should_escalate(conf, len(audio) / 16000, settings.beam_size)
                    if low:
                        details['would_escalate'] = True
                    if low and item.get('cascade', settings.confidence_cascade):
                        retry = dict(options, beam_size=quality.ESCALATE_BEAM, patience=2.0)
                        # Uma otimização opcional não pode apagar uma leitura que já terminou.
                        won = False
                        try:
                            second, _ = model.transcribe(audio, language=language_option, **retry)
                            second, dropped2 = quality.keep(list(second))
                            conf2 = quality.confidence(second)
                            won = (
                                bool(conf2)
                                and conf2['avg_logprob'] > conf['avg_logprob']
                                and quality.segunda_leitura_segura(segments, second)
                            )
                            if won:
                                segments = second
                                details = {'dropped_segments': dropped2, **conf2}
                        except (RuntimeError, OSError, ValueError, MemoryError):
                            details['escalation_failed'] = True
                        details.update(escalated=True, escalation_won=won, first_logprob=conf['avg_logprob'])
                pieces = [s.text.strip() for s in segments]
                cuts = (
                    [(float(s.end), len(p.split())) for s, p in zip(segments, pieces)]
                    if partial and all(hasattr(s, 'end') for s in segments)
                    else None
                )
                # "Obrigado." ditado de verdade fica: só cai o segmento com sinal de não-fala.
                text = ' '.join(pieces).strip()
                language = info.language
                if item['action'] == 'partial':
                    from .streaming import preview_text

                    connection.send(
                        {
                            'ok': True,
                            'text': preview_text(text),
                            'seconds': time.perf_counter() - started,
                            'cuts': locals().get('cuts'),
                        }
                    )
                    continue
                text = text.replace('[BLANK_AUDIO]', '').replace('[SILENCE]', '').strip()
                connection.send(
                    {
                        'ok': True,
                        'text': text,
                        'language': language,
                        'asr_seconds': time.perf_counter() - started,
                        'cold': cold,
                        'modelo': modelos.nome_do_modelo(settings.model_path),
                        'device': settings.device,
                        **details,
                    }
                )
            except Exception as exc:
                # Erro técnico, nunca stderr do reconhecedor nem o texto transcrito.
                msg = str(exc)
                connection.send({'ok': False, 'error': type(exc).__name__ + ': ' + msg[:350]})
    except (EOFError, BrokenPipeError, OSError):
        pass
    finally:
        model = None
        gc.collect()
        connection.close()


# Só o que muda o worker reinicia o modelo; preferências de tela ou de reunião não.
WORKER_FIELDS = (
    'model_path',
    'device',
    'compute_type',
    'language',
    'beam_size',
    'threads',
    'use_vocabulary',
    'vocabulary',
    'processing',
)


class EngineRunner:
    """Um único worker. Cancelar encerra apenas este worker e seus filhos."""

    def __init__(self) -> None:
        self.process = None
        self.connection = None
        self.key = None
        self.lock = threading.RLock()

    @staticmethod
    def key_for(settings: Settings) -> str:
        data = dataclasses.asdict(settings)
        return json.dumps({k: data[k] for k in WORKER_FIELDS}, sort_keys=True, ensure_ascii=False)

    def _ensure(self, settings: Settings) -> None:
        key = self.key_for(settings)
        if self.process is not None and self.process.is_alive() and key == self.key:
            return
        self.close()
        context = mp.get_context('spawn')
        self.connection, child = context.Pipe()
        self.process = context.Process(
            target=_worker, args=(child, dataclasses.asdict(settings)), daemon=True
        )
        self.process.start()
        child.close()
        self.key = key

    def run(
        self,
        audio: np.ndarray | None,
        settings: Settings,
        cancelled: threading.Event | None = None,
        warm: bool = False,
        partial: bool = False,
        prompt: str | None = None,
        segments: bool = False,
        *,
        limiar_vad: float = 0.35,
    ) -> dict | None:
        # Prévia ocupada é pulada, nunca fica à espera no lock/fila do final.
        if partial and not self.lock.acquire(blocking=False):
            return None
        try:
            return self._run(audio, settings, cancelled, warm, partial, prompt, segments, limiar_vad)
        finally:
            if partial:
                self.lock.release()

    def busy(self) -> bool:
        if not self.lock.acquire(blocking=False):
            return True
        self.lock.release()
        return False

    def _run(self, audio, settings, cancelled, warm, partial, prompt=None, segments=False, limiar_vad=0.35):
        with self.lock:
            if partial and warm:
                raise ValueError('Prévia e aquecimento são ações diferentes.')
            # A janela da prévia vai até 28 s (app.schedule_preview); o limite antigo de 20 s fazia toda prévia
            # falhar em silêncio quando a fala passava de 20 s sem corte confirmado.
            if partial and audio is not None and len(audio) > 28 * 16000:
                raise ValueError('Prévia deve usar no máximo 28 segundos.')
            if cancelled is not None and cancelled.is_set():
                raise Cancelled()
            if not warm:
                if audio is None or len(audio) < 1600:
                    raise ValueError('Gravação curta demais. Segure o atalho e aguarde o indicador.')
                if not np.isfinite(audio).all():
                    raise ValueError('Áudio inválido.')
                quiet = float(np.max(np.abs(audio))) < 0.0008
                if partial:
                    quiet = quiet or float(np.sqrt(np.mean(audio[-9600:] * audio[-9600:]))) < 0.0008
                if quiet:
                    return {
                        'ok': True,
                        'text': '',
                        'segments': [],
                        'asr_seconds': 0.0,
                        'cold': False,
                        'modelo': modelos.nome_do_modelo(settings.model_path),
                        'device': settings.device,
                        'silence': True,
                        'seconds': 0.0,
                        'roundtrip_seconds': 0.0,
                    }
                # Só ditado e prévia; reuniões conservam seu áudio e seus níveis.
                if settings.whisper_boost and not segments:
                    audio = boost_quiet(audio)
            self._ensure(settings)
            if cancelled is not None and cancelled.is_set():
                self._terminate()
                raise Cancelled()
            proc, conn = self.process, self.connection
            start = time.perf_counter()
            from .resources import Sampler

            # O modelo roda dentro deste worker: não há processo filho para somar.
            sampler = Sampler(proc.pid, include_children=False)
            next_sample = start + 0.25
            action = (
                'warm' if warm else ('partial' if partial else ('segments' if segments else 'transcribe'))
            )
            request = {'action': action, 'audio': audio}
            if action == 'transcribe':
                request.update(limiar_vad=limiar_vad, cascade=settings.confidence_cascade)
            if partial:
                request['phrases'] = settings.live_field
            if prompt is not None:
                request['prompt'] = prompt
            conn.send(request)
            while True:
                if cancelled is not None and cancelled.is_set():
                    self._terminate()
                    raise Cancelled()
                if time.perf_counter() - start > 300:
                    self._terminate()
                    raise TimeoutError(
                        'Processamento excedeu cinco minutos. Áudio permanece nesta sessão para nova tentativa.'
                    )
                if conn.poll(0.025):
                    try:
                        result = conn.recv()
                    except EOFError as exc:
                        raise RuntimeError(
                            'Motor encerrou inesperadamente. Verifique memória e bibliotecas locais.'
                        ) from exc
                    if not result.get('ok'):
                        raise RuntimeError(result.get('error', 'Falha no motor local.'))
                    result.update(sampler.result())
                    result['roundtrip_seconds'] = time.perf_counter() - start
                    return result
                if not proc.is_alive():
                    raise RuntimeError(
                        'Motor local encerrou inesperadamente. Nenhum áudio foi enviado à internet.'
                    )
                if time.perf_counter() >= next_sample:
                    sampler.sample()
                    next_sample = time.perf_counter() + 0.25

    def _terminate(self) -> None:
        process = self.process
        if process is not None:
            try:
                import psutil

                parent = psutil.Process(process.pid)
                children = parent.children(recursive=True)
                for child in children:
                    try:
                        child.terminate()
                    except psutil.Error:
                        pass
                if process.is_alive():
                    process.terminate()
                process.join(timeout=2)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=1)
            except (OSError, ValueError):
                pass
            except Exception:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=1)
        if self.connection is not None:
            try:
                self.connection.close()
            except OSError:
                pass
        self.connection, self.process, self.key = None, None, None

    def close(self) -> None:
        # A interface chama close após sinalizar cancelamento. Não aguarda o lock de inferência.
        self._terminate()
