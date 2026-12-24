# Como contribuir

Toda ajuda vale: contar o que não funcionou, sugerir uma ideia, corrigir um texto ou escrever código.

## Contar um problema ou dar uma ideia

Abra uma [issue](https://github.com/maauricioozy/voz-local/issues/new/choose) e escolha o formulário. Escreva com as suas palavras. Um print ajuda, desde que você cubra nomes e dados pessoais. Não envie gravação da sua voz nem de reunião. Falha de segurança tem um caminho próprio, em [SECURITY.md](SECURITY.md).

Um relato que ajuda muito: em qual computador o ditado funcionou, com que placa ou processador e em quanto tempo. O app foi medido em uma máquina só.

## Mudar o código

1. Faça um fork e crie um ramo.
2. Prepare o ambiente e rode os testes como está em [Para quem programa](../README.md#para-quem-programa). Eles não abrem o microfone, não usam a placa de vídeo e não tocam no Voz Local que você usa.
3. Se a mudança mexe em janela, rode também `python tools/fotografar.py telas` e veja a tela.
4. Rode `ruff format .` e `ruff check .`.
5. Abra o pull request contando o que muda para quem usa.

Para o app continuar confiável:

- Nada sai do computador. Download é assunto do instalador, com tamanho avisado antes e resumo conferido depois.
- Na dúvida, o ditado não mexe no texto da pessoa: melhor deixar no Ctrl + V do que escrever no lugar errado.
- Peça nova só quando ela elimina mais código do que traz. As listas em `instalador/` são geradas com o [uv](https://docs.astral.sh/uv/), e o comando está no topo de cada uma.
- Defeito corrigido ganha um teste que falha sem a correção.
- Dados de exemplo são inventados.

Ao participar, você concorda com o [código de conduta](CODE_OF_CONDUCT.md).
