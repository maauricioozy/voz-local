"""Reabre o painel na instância existente, por uma conexão local do usuário."""

import hashlib
import os
import sys

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .core import home_dir, private_dir


def endpoint():
    folder = private_dir(home_dir())
    if sys.platform == 'win32':
        profile = hashlib.sha256(os.path.normcase(str(folder.resolve())).encode('utf-8')).hexdigest()
        return 'VozLocal-' + profile
    return str(folder / 'painel.sock')


def reveal_existing(owner_pid, calibrar=False):
    client = QLocalSocket()
    client.connectToServer(endpoint())
    if not client.waitForConnected(500):
        return False
    if sys.platform == 'win32' and owner_pid:
        import ctypes

        # Transfere a permissão de foco quando o atalho foi aberto pelo usuário.
        ctypes.windll.user32.AllowSetForegroundWindow(owner_pid)
    # O segundo processo ainda não entrou em app.exec(). No Windows o pipe
    # precisa processar eventos para concluir a escrita, mesmo após flush().
    espera = QEventLoop()
    limite = QTimer()
    limite.setSingleShot(True)
    limite.timeout.connect(espera.quit)
    client.bytesWritten.connect(lambda *_: espera.quit() if not client.bytesToWrite() else None)
    client.disconnected.connect(espera.quit)
    mensagem = b'calibrar\n' if calibrar else b'mostrar\n'
    if client.write(mensagem) != len(mensagem):
        client.abort()
        return False
    client.flush()
    if client.bytesToWrite():
        limite.start(900)
        espera.exec()
        limite.stop()
    sent = client.bytesToWrite() == 0
    client.disconnectFromServer()
    return sent


def serve_reopen(parent, reveal, calibrar=None):
    name = endpoint()
    QLocalServer.removeServer(name)
    server = QLocalServer(parent)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)

    def connected():
        while server.hasPendingConnections():
            client = server.nextPendingConnection()
            buffer = bytearray()

            def read(client=client, buffer=buffer):
                buffer.extend(bytes(client.readAll()))
                if len(buffer) > 32:
                    client.abort()
                    return
                if b'\n' in buffer:
                    if buffer == b'mostrar\n':
                        reveal()
                    elif buffer == b'calibrar\n' and calibrar is not None:
                        calibrar()
                    client.disconnectFromServer()

            client.readyRead.connect(read)
            client.disconnected.connect(client.deleteLater)
            timeout = QTimer(client)
            timeout.setSingleShot(True)
            timeout.timeout.connect(client.abort)
            timeout.start(2000)
            read()

    server.newConnection.connect(connected)
    if not server.listen(name):
        raise RuntimeError('Não foi possível preparar a reabertura do painel: ' + server.errorString())
    return server
