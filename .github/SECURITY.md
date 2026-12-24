# Segurança

Encontrou uma falha? Conte em particular: na página do projeto, abra **Security** e clique em [**Report a vulnerability**](https://github.com/maauricioozy/voz-local/security/advisories/new). Só o autor lê. Informe a versão, o que dá para fazer com a falha e como repetir.

Não coloque áudio, transcrição, senha ou dado pessoal no relato, e não abra uma issue pública sobre o assunto antes da correção.

## O que o app já faz

- **Internet.** Só o instalador baixa arquivos. Cada um tem o tamanho e o resumo criptográfico (SHA-256) escritos no código, e o que não confere é descartado. Depois de instalado, o próprio app recusa conexões de rede. É uma trava dentro do programa, não um firewall.
- **Microfone.** Liga quando você pede: no atalho, no botão de gravar, no teste do microfone, na calibração ou na reunião. O som do computador só é capturado na reunião.
- **Teclado e mouse.** Para reconhecer os atalhos, o app pergunta ao Windows se certas teclas estão apertadas naquele instante. Ele nunca anota o que você digita. Em dois casos, com opções que vêm desligadas, o Windows passa a avisar o app de cada tecla ou clique:
  - com **Escrever no campo enquanto falo**, só durante o ditado, e ele guarda apenas se `Ctrl`, `Alt`, `Shift`, `Win`, `Backspace`, `Delete` e as setas dos lados estão apertadas;
  - com **Botões laterais do mouse**, e ele usa apenas esses dois botões.

  O código está em [`hotkeys.py`](../voz_local/hotkeys.py) e [`teclas_fisicas.py`](../voz_local/teclas_fisicas.py).
- **Senhas.** Campo de senha é recusado: o ditado não entra nele.
- **Computador.** Instala na pasta do seu usuário, sem senha de administrador.

Os ditados, o dicionário e as reuniões ficam em arquivos comuns na sua conta do Windows, sem criptografia própria. Quem entra na sua conta consegue abrir.

A versão mais recente é a que recebe correções.
