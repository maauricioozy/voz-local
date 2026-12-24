"""Uma sessão de escrita em um único campo. Os arredores nunca vão para disco.

Cada alteração tem duas pré-condições: mesmo destino e exatamente o texto e
cursor esperados. A seleção é conferida antes de substituir e a edição é lida
de volta. Em caso de dúvida não há segunda tentativa de escrita.
"""

from __future__ import annotations

from dataclasses import dataclass
import time

from .campo_vivo import common_prefix, final_plan
from .native import UnconfirmedInsertion


class CampoAlterado(PermissionError):
    def __init__(self):
        super().__init__('O campo, a seleção ou o cursor mudou. Confira o ditado na aba Ditado.')


class SemIntervalo(Exception):
    """O provedor não dispõe de um cursor verificável, usar somente o final."""


class SemConfirmacaoFinal(PermissionError):
    """Nunca repetir automaticamente um envio de resultado incerto."""


@dataclass(frozen=True, repr=False)
class Leitura:
    antes: str
    trecho: str
    depois: str

    @property
    def texto(self):
        return self.antes + self.trecho + self.depois


class Composicao:
    def __init__(self, editor):
        self.editor = editor
        self.inicio = editor.ler()
        if self.inicio.trecho:
            # Não substituir uma seleção prévia por uma hipótese especulativa.
            raise CampoAlterado()
        self.texto = ''
        self.cursor = 0
        self.interrompida = False
        self.tentou_escrever = False
        self.atualizacoes = 0
        self.passo = 'inicio'
        self.divergencia = ''

    def diagnostico(self, exc):
        # Só códigos constantes. Nunca guardar exceções, intervalos, títulos
        # ou fragmentos do texto da pessoa.
        erro = exc.__cause__ if exc.__cause__ is not None else exc
        especie = (
            'foco'
            if isinstance(erro, CampoAlterado)
            else 'intervalo'
            if isinstance(erro, SemIntervalo)
            else 'windows'
            if isinstance(erro, OSError)
            else 'envio'
            if isinstance(erro, RuntimeError)
            else 'provedor'
        )
        return self.passo + '_' + (self.divergencia or especie)

    @staticmethod
    def diferenca(atual, esperado, anterior):
        if atual == anterior:
            return 'sem_resposta'
        if atual.texto == esperado.texto:
            return 'selecao' if atual.trecho or esperado.trecho else 'cursor'
        if atual.texto.strip() == esperado.texto.strip():
            return 'espacos'
        if atual.texto.replace('\ufffc', '').replace('\u200b', '') == esperado.texto:
            return 'marcador'
        if atual.antes == esperado.antes:
            return 'depois'
        if atual.depois == esperado.depois:
            if esperado.antes.startswith(atual.antes):
                return 'incompleto'
            if atual.antes.startswith(esperado.antes):
                return 'excedente'
            return 'antes'
        return 'conteudo'

    def _esperado(self, a, b):
        return Leitura(
            self.inicio.antes + self.texto[:a], self.texto[a:b], self.texto[b:] + self.inicio.depois
        )

    def _conferir(self, esperado, permitido, anterior=None):
        # Alguns provedores publicam a seleção ou a nova palavra depois da
        # chamada. Esperar só a leitura, sem repetir a operação de escrita.
        limite = time.monotonic() + (0.42 if anterior is not None else 0.14)
        self.divergencia = ''
        while permitido():
            try:
                atual = self.editor.ler()
            except SemIntervalo:
                # O Chromium pode publicar o novo texto antes de atualizar o
                # intervalo. Só aguardar após uma operação já solicitada.
                if anterior is None or time.monotonic() >= limite:
                    raise CampoAlterado() from None
                time.sleep(0.008)
                continue
            if atual == esperado:
                self.divergencia = ''
                return
            self.divergencia = self.diferenca(atual, esperado, anterior)
            if anterior is None or time.monotonic() >= limite:
                break
            if atual.texto not in (anterior.texto, esperado.texto):
                # Um envio Unicode pode estar parcialmente aplicado.
                if not (atual.texto.startswith(anterior.antes) and atual.texto.endswith(anterior.depois)):
                    break
            time.sleep(0.008)
        raise CampoAlterado()

    def _selecionar(self, a, b, permitido):
        if not 0 <= a <= b <= len(self.texto):
            raise CampoAlterado()
        atual = self._esperado(self.cursor, self.cursor)
        self.passo = 'antes'
        self._conferir(atual, permitido)
        if a == b == self.cursor:
            return
        alvo = self._esperado(a, b)
        self.passo = 'marcar'
        self.editor.selecionar(atual, alvo)
        self.passo = 'selecao'
        self._conferir(alvo, permitido, atual)

    def _trocar(self, a, b, novo, permitido):
        self._selecionar(a, b, permitido)
        anterior = self._esperado(a, b)
        if not permitido():
            raise CampoAlterado()
        self.tentou_escrever = True
        try:
            self.passo = 'escrever'
            self.editor.substituir(novo, anterior)
            self.texto = self.texto[:a] + novo + self.texto[b:]
            self.cursor = a + len(novo)
            self.passo = 'leitura'
            self._conferir(self._esperado(self.cursor, self.cursor), permitido, anterior)
        except (CampoAlterado, PermissionError, UnconfirmedInsertion):
            raise
        except Exception as exc:
            raise UnconfirmedInsertion(0) from exc

    def atualizar(self, texto, permitido, *, final=False):
        if self.interrompida:
            raise CampoAlterado()
        try:
            if any(ord(c) < 32 and c not in '\n\t' for c in texto):
                raise ValueError('Caractere de controle no ditado.')
            if texto == self.texto:
                self.passo = 'confirmar'
                self._conferir(self._esperado(self.cursor, self.cursor), permitido)
                return len(texto)
            # A hipótese costuma crescer apenas à direita. Na conclusão,
            # pontuação e acentos distantes são corrigidos por intervalo.
            n = common_prefix(self.texto, texto)
            edits = [(n, len(self.texto), texto[n:])]
            if final and texto and n < len(self.texto):
                kind, plan = final_plan(self.texto, texto)
                if kind == 'trechos':
                    edits = reversed(plan)
            for a, b, novo in edits:
                self._trocar(a, b, novo, permitido)
            if self.cursor != len(texto):
                self._selecionar(len(texto), len(texto), permitido)
                self.cursor = len(texto)
            if self.texto != texto:
                raise CampoAlterado()
            self.atualizacoes += 1
            return len(texto)
        except Exception:
            self.interrompida = True
            raise


# O limite protege a interface de documentos gigantes. Nunca confiar em
# uma leitura truncada, inclusive se o trecho procurado aparece no começo.
LIMITE = 32760


def _unidades(texto):
    return len(texto.encode('utf-16-le')) // 2


def _normalizar(texto):
    return texto.replace('\r\n', '\n').replace('\r', '\n').replace('\xa0', ' ')


class EditorWin32:
    """EDIT e RichEdit, inclusive o controle do Bloco de Notas do Windows 11."""

    def __init__(self, native, origem, hwnd, rich):
        self.native, self.origem = native, origem
        self.hwnd, self.rich = hwnd, rich
        import ctypes as c
        from ctypes import wintypes as w

        # Assinatura privada: Native._win_replacesel recebe uma string, mas
        # EM_SETSEL recebe índices. Não alterar argtypes de uma função comum.
        self.enviar = c.WINFUNCTYPE(
            c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, c.POINTER(c.c_size_t)
        )(('SendMessageTimeoutW', c.WinDLL('user32')))

    def _mensagem(self, msg, wp=0, lp=0):
        import ctypes as c

        out = c.c_size_t()
        if not self.enviar(self.hwnd, msg, wp, lp, 0x0002, 260, c.byref(out)):
            raise SemIntervalo()
        return out.value

    def _checar(self):
        if self.native.focus() != self.origem or self.native.edit_hwnd(self.origem) != (self.hwnd, self.rich):
            raise CampoAlterado()

    def _pos(self, texto):
        return _unidades(texto if self.rich else texto.replace('\n', '\r\n'))

    def ler(self):
        import ctypes as c

        self._checar()
        if self._mensagem(0x000E) >= LIMITE:  # WM_GETTEXTLENGTH
            raise SemIntervalo()
        buf = c.create_unicode_buffer(LIMITE + 1)
        if self._mensagem(0x000D, len(buf), c.addressof(buf)) >= LIMITE:
            raise SemIntervalo()
        sel = self._mensagem(0x00B0)  # EM_GETSEL, máximo de 32.760 unidades
        a, b = sel & 65535, (sel >> 16) & 65535
        raw = buf.value
        if self.rich:
            raw = raw.replace('\r\n', '\r')
        raw = raw.encode('utf-16-le')
        if not 0 <= a <= b <= len(raw) // 2:
            raise SemIntervalo()
        parts = raw[: 2 * a], raw[2 * a : 2 * b], raw[2 * b :]
        return Leitura(*(_normalizar(x.decode('utf-16-le')) for x in parts))

    def selecionar(self, atual, alvo):
        self._checar()
        a = self._pos(alvo.antes)
        self._mensagem(0x00B1, a, a + self._pos(alvo.trecho))  # EM_SETSEL

    def substituir(self, texto, alvo):
        if self.ler() != alvo:
            raise CampoAlterado()
        self.native._win_replacesel(self.hwnd, texto.replace('\n', '\r\n'))


class EditorAcessivel:
    """TextPattern da UI Automation. Sem setas, sem colar, sem SetValue global."""

    def __init__(self, native, origem):
        self.native, self.origem = native, origem

    def _padrao(self):
        n, o = self.native, self.origem
        if n.focus() != o:
            raise CampoAlterado()
        el = n.ax.GetFocusedElement()
        if (
            not el
            or el.CurrentIsPassword
            or tuple(el.GetRuntimeId()) != o.token[2]
            or int(el.CurrentProcessId) != o.token[1]
        ):
            raise CampoAlterado()
        try:
            return el.GetCurrentPattern(10014).QueryInterface(n.uia_module.IUIAutomationTextPattern)
        except Exception as exc:
            raise SemIntervalo() from exc

    @staticmethod
    def _texto(r):
        texto = r.GetText(LIMITE)
        if texto is None or _unidades(texto) >= LIMITE:
            raise SemIntervalo()
        return _normalizar(texto)

    def _ler(self):
        padrao = self._padrao()
        selecao = padrao.GetSelection()
        if not selecao or selecao.Length != 1:
            raise SemIntervalo()
        sel = selecao.GetElement(0)
        doc = padrao.DocumentRange
        esquerda, direita = doc.Clone(), doc.Clone()
        esquerda.MoveEndpointByRange(1, sel, 0)
        direita.MoveEndpointByRange(0, sel, 1)
        atual = Leitura(self._texto(esquerda), self._texto(sel), self._texto(direita))
        if atual.texto != self._texto(doc):
            raise SemIntervalo()
        # Chromium expõe <p><br></p> como uma quebra solitária. Ela some
        # ao escrever a primeira letra e volta ao cancelar o ditado.
        if '/Chrome/' in self.origem.kind and atual in (Leitura('', '', '\n'), Leitura('', '', '\ufffc')):
            atual = Leitura('', '', '')
        return atual, sel

    def ler(self):
        return self._ler()[0]

    def inserir_final(self, texto, permitido):
        """Uma entrega, seguida só de leitura. A fila do Windows não é um recibo do editor."""
        try:
            antes = self.ler()
        except CampoAlterado:
            raise
        except Exception:
            # O atalho de inserção continua disponível se faltar TextPattern.
            # Um envio sem confirmação também dá direito à cópia de recuperação.
            antes = None
        enviados = self.native.insert(texto, self.origem, permitido)
        if antes is not None:
            esperado = Leitura(antes.antes + _normalizar(texto), '', antes.depois)
            limite = time.monotonic() + 0.45
            while permitido():
                try:
                    if self.ler() == esperado:
                        return enviados
                except CampoAlterado:
                    break
                except SemIntervalo:
                    pass
                except Exception:
                    break
                if time.monotonic() >= limite:
                    break
                time.sleep(0.015)
        raise SemConfirmacaoFinal('O editor não confirmou o texto.')

    def posicao(self, trecho):
        """Última linha da hipótese sem alterar a seleção. Somente se o
        provedor devolver o trecho exato e sua geometria real."""
        if not trecho:
            return None
        padrao = self._padrao()
        ranges = padrao.GetSelection()
        if not ranges or ranges.Length != 1:
            return None
        r = ranges.GetElement(0)
        if self._texto(r) or r.MoveEndpointByUnit(0, 0, -len(trecho)) != -len(trecho):
            return None
        if self._texto(r) != trecho:
            return None
        boxes = r.GetBoundingRectangles()
        return tuple(boxes[-4:]) if boxes and len(boxes) % 4 == 0 else None

    @staticmethod
    def _mover(r, delta):
        if delta:
            if r.MoveEndpointByUnit(0, 0, delta) != delta:
                raise SemIntervalo()
            r.MoveEndpointByRange(1, r, 0)

    def selecionar(self, atual, alvo):
        lido, r = self._ler()
        if lido != atual:
            raise CampoAlterado()
        # Partir da posição confirmada evita confundir texto repetido.
        a = len(alvo.antes) - len(atual.antes)
        self._mover(r, a)
        if alvo.trecho:
            if r.MoveEndpointByUnit(1, 0, len(alvo.trecho)) != len(alvo.trecho):
                raise SemIntervalo()
        if self._texto(r) != alvo.trecho:
            raise CampoAlterado()
        r.Select()

    def substituir(self, texto, alvo):
        n = self.native
        if self.ler() != alvo:
            raise CampoAlterado()
        plan = n._lift_plan()
        if plan is None or n.u.GetForegroundWindow() != self.origem.token[0]:
            raise CampoAlterado()
        if texto:
            # Um lote atômico do Windows. Nunca gera uma tecla Enter ou Tab.
            n._win_unicode(texto, plan)
        elif alvo.trecho:
            # Delete só atua sobre uma seleção relida e exata.
            n._win_wrapped([(0x2E, 0, 1), (0x2E, 0, 3)], plan)


def abrir(native, origem):
    if not origem.editable or origem.privacy_unknown or not origem.token:
        raise CampoAlterado()
    hwnd = native.edit_hwnd(origem)
    editor = EditorWin32(native, origem, *hwnd) if hwnd else EditorAcessivel(native, origem)
    try:
        return Composicao(editor)
    except CampoAlterado:
        raise
    except Exception as exc:
        raise SemIntervalo() from exc
