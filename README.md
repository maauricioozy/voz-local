<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/capa-escuro.png">
    <img src="docs/capa-claro.png" alt="Voz Local. Fale. O texto aparece onde o cursor está.">
  </picture>
</p>

Ditado e transcrição de reuniões em português, feitos **no seu próprio computador**. É para quem escreve muito e prefere falar, sem mensalidade e sem mandar a voz para a internet.

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licen%C3%A7a-MIT-0f7b6c?style=flat-square" alt="Licença MIT"></a>
  <img src="https://img.shields.io/badge/Windows-141416?style=flat-square" alt="Windows">
  <a href="https://github.com/maauricioozy/voz-local/releases/latest"><img src="https://img.shields.io/github/v/release/maauricioozy/voz-local?style=flat-square&label=vers%C3%A3o&color=0f7b6c" alt="Versão mais recente"></a>
  <a href="https://github.com/maauricioozy/voz-local/actions/workflows/testes.yml"><img src="https://img.shields.io/github/actions/workflow/status/maauricioozy/voz-local/testes.yml?branch=main&style=flat-square&label=testes&color=0f7b6c" alt="Situação dos testes"></a>
</p>

**[Baixar](https://github.com/maauricioozy/voz-local/releases/latest/download/voz-local.zip)** · **[Instalar](#instalar)** · **[Como usar](#como-usar)** · **[English](README.en.md)**

<p align="center">
  <img src="docs/demo.gif" alt="Ctrl e Alt ficam apertados, o indicador se mexe com a voz e mostra as palavras. Ao soltar, a mensagem inteira entra no campo.">
</p>

<p align="center"><sub>O indicador, as palavras e o tempo são do app, gravados em um computador com placa NVIDIA. A voz é sintética, e a janela de mensagem foi desenhada para a demonstração.</sub></p>

## O que ele faz

### Escreve onde o cursor está

Clique em um campo de texto, segure `Ctrl` + `Alt`, fale e solte. O texto entra com pontuação e acentos e, se o campo não aceitar, fica na janela do app para você copiar.

<img src="docs/telas/ditado.png" alt="Aba Ditado com o texto pronto para revisar e os botões Copiar texto e Gravar para revisar.">

### Mostra que está ouvindo

Um indicador se mexe com a sua voz e mostra as palavras enquanto você fala. São 11 modelos, e uma barrinha na borda da tela lembra que o app está ligado.

<img src="docs/telas/indicadores.png" alt="Os 11 modelos de indicador e a barrinha na borda da tela, na cor jade.">

### Aprende os seus nomes

Cadastre pessoas, marcas e termos do seu trabalho. O dicionário dá a pista ao modelo e troca as grafias erradas que você cadastrar. Os atalhos de texto vão além: você fala uma palavra e entra um texto inteiro.

<img src="docs/telas/dicionario.png" alt="Aba Dicionário com termos como Ateliê Kiwi e Padaria do Bairro, as grafias alternativas e quantas vezes cada um foi usado.">

### Transcreve a reunião inteira

O app grava o seu microfone e o som do computador, separa as vozes e entrega um [arquivo de texto](docs/exemplo-de-ata.md) com a hora e quem falou.

<img src="docs/telas/ata.png" alt="Transcrição de uma reunião de exemplo, com horário, Você, Participante A e Participante B.">

> **Confira antes de usar.** Este exemplo, feito com vozes sintéticas, está como saiu do app. Em 00:00:51 a fala era "Monto, sim", e ele escreveu "Manto, sim".

### Usa a força do computador que você tem

Com placa de vídeo NVIDIA de 4 GB ou mais, ele roda o modelo grande (modelo é o arquivo treinado que transforma voz em texto). Sem ela, usa um modelo menor no processador e avisa que demora mais e erra mais.

<img src="docs/telas/configuracoes.png" alt="Aba Configurações com microfone, escolha entre placa e processador e atalhos.">

Do momento em que você solta o atalho até o texto ficar pronto:

| Tamanho da fala | Com placa NVIDIA | Só com processador |
|---|---|---|
| 13 segundos | 0,6 s | 2,3 s |
| 26 segundos | 0,4 s | 2,6 s |
| 49 segundos | 1,0 s | 4,4 s |

<sub>Medido em um computador só (Ryzen 5 7600X e RTX 4070), com voz sintética do Windows e o texto ao vivo ligado. Cada número é o mais lento de duas ou três medições. Com outros programas ocupando quase todo o processador, os mesmos áudios levaram de 1,1 a 2,4 s com placa e de 3,8 a 10,5 s sem ela.</sub>

### Se ajusta à sua voz

Em **Calibrar voz** você lê 19 frases, em cerca de 5 minutos. O app testa ajustes com a sua voz e o seu microfone e só sugere trocar se o resultado melhorar.

<img src="docs/telas/calibrar-voz.png" alt="Janela Calibrar voz na primeira de 19 frases.">

E mais: ditado com as mãos livres, pontuação falada, volume do computador que abaixa enquanto você dita e estatísticas de uso.

## Instalar

Você precisa do Windows 11 de 64 bits e de internet na hora de instalar. Não precisa de senha de administrador.

| Seu computador | Baixa | Ocupa no disco |
|---|---|---|
| Com placa NVIDIA | 2,5 GB | 3,3 GB |
| Sem placa NVIDIA | 0,7 GB | 1,2 GB |
| Corretor de texto, opcional | mais 1,1 GB | mais 1,2 GB |

1. Baixe o [voz-local.zip](https://github.com/maauricioozy/voz-local/releases/latest/download/voz-local.zip).
2. Clique com o botão direito no arquivo, abra **Propriedades**, marque **Desbloquear** e clique em **OK**. O Windows costuma barrar instalador que vem da internet sem assinatura digital paga, e este passo avisa que você confia no arquivo.
3. Clique com o botão direito de novo, escolha **Extrair Tudo** e abra a pasta que aparecer.
4. Dê dois cliques em **INSTALAR**.
5. Leia o que aparece na janela preta. Ela diz o tamanho de tudo antes de baixar e só começa depois da sua resposta. Na dúvida, aperte `Enter`.

Quando aparecer **Tudo certo**, o Voz Local abre e fica perto do relógio. Pode apagar a pasta e o `.zip`: o programa já foi para o lugar dele.

> **E se faltar o Python?** É a linguagem em que o app foi escrito, gratuita. A janela explica e pergunta se pode instalar pelo winget, o instalador de programas que já vem no Windows.

### Atualizar e desinstalar

- **Atualizar:** baixe a versão nova e repita os passos. Dicionário, configurações e transcrições continuam, e o que já foi baixado não baixa de novo.
- **Desinstalar:** Menu Iniciar, **Desinstalar Voz Local**. Ele pergunta antes de tirar o programa e os modelos, e só apaga seus dados se você digitar APAGAR. As transcrições de reunião ficam na sua pasta Documentos.

## Como usar

| Você quer | Faça assim |
|---|---|
| Ditar em outro programa | Clique no campo, segure `Ctrl` + `Alt`, fale e solte |
| Cancelar | `Esc` |
| Ditar sem segurar nada | Toque `Ctrl` + `Win`, os do lado esquerdo. Toque de novo para terminar |
| Colar de novo o último texto | `Alt` + `Shift` + `V` |
| Falar e revisar antes | Aba **Ditado**, **Gravar para revisar** |
| Ensinar um nome | Aba **Dicionário**, **Adicionar** |
| Transcrever uma reunião | Aba **Reuniões**, **Iniciar gravação da reunião**. No fim, **Parar e transcrever** |
| Trocar "Participante A" pelo nome | Aba **Reuniões**, **Nomear participantes** |
| Corrigir o que você digitou | Toque `Ctrl` + `Shift` + `Win`, os do lado esquerdo. Precisa do corretor opcional |
| Falar a pontuação | Aba **Configurações**, ligue **Pontuação falada** e diga "vírgula" ou "nova linha" |
| Mudar o atalho ou o indicador | Aba **Configurações** |

Viu um `?` ao lado de uma opção? Passe o mouse nele para ver o que ela faz.

<img src="docs/telas/reunioes.png" alt="Aba Reuniões com nome, plataforma, pasta das transcrições e o botão Iniciar gravação da reunião.">

> **Avise antes de gravar.** Diga às pessoas da reunião que você vai gravar e transcrever.

## Privacidade

- A transcrição acontece no seu computador. Não há cadastro, conta nem estatística enviada.
- Depois de instalado, o app não usa a internet. Uma trava dentro dele recusa conexões do código Python. Ela não é um firewall: não vigia outros programas.
- Quem usa a internet é o instalador, para baixar os programas de apoio em pypi.org, os modelos em huggingface.co e, se você quiser o corretor, um programa em github.com.
- O áudio do ditado fica só na memória e some ao terminar.
- O áudio da reunião fica no seu computador até a transcrição acabar e depois é apagado, a não ser que você marque **Guardar também o áudio (WAV)**.
- As leituras da calibração ficam no seu computador até você clicar em **Apagar gravações**.
- O histórico vem desligado. Ligado, guarda até 200 ditados por 7 dias. Os números de uso vêm ligados e guardam só contagens e tempos, sem texto.
- O app olha o teclado só para reconhecer os atalhos e não anota o que você digita. O [SECURITY.md](.github/SECURITY.md) mostra como isso é feito.
- Campo de senha nunca é lido. Nos outros, o app pode ler o campo na memória, por um instante, para conferir se o texto entrou. Duas opções que vêm desligadas leem por mais tempo, e a aba **Histórico**, em **Privacidade**, explica cada caso.
- Dicionário, configurações e histórico ficam em `%LOCALAPPDATA%\Voz Local`. As transcrições, em `Documentos\Voz Local\Reuniões`.

<img src="docs/telas/historico.png" alt="Aba Histórico com seis ditados de exemplo e as abas Estatísticas e Privacidade.">

## Limites

O que ele não faz:

- Não funciona em Mac, Linux nem celular.
- Não resume a reunião: entrega o que foi dito, com hora e participante.
- Não acerta tudo. Nome próprio, número e fala baixa pedem conferência, e a separação de vozes é uma estimativa.
- Placa AMD ou Intel não acelera: nesses computadores ele usa o processador.
- Cada ditado vai até 5 minutos. Aí ele para sozinho e transcreve o que ouviu.
- O corretor opcional não é instantâneo. Levou cerca de 3 segundos por mensagem com placa e de 4 a 7 sem ela. Na primeira vez, ou com o computador ocupado, chegou a 47. Passou de 1 minuto, ele desiste e arruma só os acentos mais comuns.

O que não foi testado:

- Só foi instalado e medido em um computador, com Windows 11, Ryzen 5 7600X, 32 GB de memória e RTX 4070. Windows 10, placas NVIDIA mais antigas e computadores mais simples não foram testados.
- Os tempos e os acertos foram medidos com voz sintética. Sotaque, ruído e microfone ruim não foram medidos.
- O microfone de verdade e a captura do som de uma chamada não foram testados nesta versão pública. O ditado, a transcrição da reunião e a separação de vozes foram testados com áudio gravado.
- A entrada do texto foi testada com campos simulados. Cada programa trata o texto de um jeito e pode haver diferença.
- O bloqueio do Windows a arquivos baixados e a instalação do Python em um computador que nunca teve Python não foram testados.

## Perguntas comuns

<details>
<summary><b>Preciso saber programar?</b></summary>

Não. É baixar, extrair e dar dois cliques.
</details>

<details>
<summary><b>O Windows não deixou abrir o instalador.</b></summary>

Faltou o passo 2. Apague a pasta extraída, volte ao arquivo ZIP, marque **Desbloquear** em **Propriedades** e extraia de novo.
</details>

<details>
<summary><b>Está lento. O que eu faço?</b></summary>

Em Configurações, desligue **Mostrar o texto enquanto fala**. Sem placa NVIDIA, esse texto ao vivo disputa o processador com a transcrição final. Fechar programas pesados também ajuda.
</details>

<details>
<summary><b>Ctrl + Alt abre um menu no programa que eu uso.</b></summary>

Troque o atalho em Configurações, **Gravar ditado**. A tecla `F8` é uma boa opção: segura do mesmo jeito.
</details>

<details>
<summary><b>O texto não entrou no campo. Perdi o ditado?</b></summary>

Não. Ele fica na aba Ditado e também é copiado: basta `Ctrl` + `V`. Quem não quer essa cópia desliga **Copiar o ditado completo se a inserção falhar** em Configurações.
</details>

<details>
<summary><b>Funciona com o Zoom, o Meet e o Teams?</b></summary>

O app grava o som que sai do computador, então não depende do programa da chamada. Para esses três, ele também tenta perceber quando a chamada começa, para sugerir a gravação, e quando acaba, para parar sozinho.
</details>

<details>
<summary><b>Ele entende outros idiomas?</b></summary>

O app foi feito e ajustado para português do Brasil. Outros idiomas não foram testados.
</details>

<details>
<summary><b>Por que não tem um .exe?</b></summary>

Um `.exe` sem assinatura digital paga costuma ser barrado pelo Windows. Com o **INSTALAR.cmd**, você pode abrir o arquivo no Bloco de Notas e ler o que ele faz antes de rodar.
</details>

## Para quem programa

Python 3.11 a 3.14, PySide6 na tela e faster-whisper na transcrição.

```text
voz_local/     o app: janela, gravação, transcrição, dicionário, reuniões e indicadores
instalador/    instalar, desinstalar e as listas de peças com hash
tests/         regras, telas e instalador; instalado.py abre o app já instalado
tools/         gera o ícone, as fotos e o GIF desta página
docs/          imagens, exemplo de transcrição e licenças de terceiros
```

### Rodar e testar

```bat
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install --require-hashes -r instalador\requirements.txt
.venv\Scripts\python -m pip install -r tests\requirements.txt

set VOZ_LOCAL_HOME=%CD%\dados
set QT_QPA_PLATFORM=offscreen
.venv\Scripts\python -m unittest discover -s tests
.venv\Scripts\ruff check .
.venv\Scripts\ruff format --check .
```

Os testes não abrem o microfone, não usam a placa de vídeo e não tocam no Voz Local que você usa. Para abrir o app a partir do código, rode o **INSTALAR.cmd** uma vez, para ter os modelos, e depois `.venv\Scripts\python -m voz_local.app`. Para usar a placa NVIDIA assim, instale também o `instalador\requirements-gpu.txt`.

| Variável | Para quê |
|---|---|
| `VOZ_LOCAL_HOME` | Outra pasta para configurações, dicionário e histórico |
| `VOZ_LOCAL_MODELOS` | Outra pasta para os modelos |
| `VOZ_LOCAL_PROGRAMA` | Outra pasta para o programa, na instalação |
| `VOZ_LOCAL_CUDA_DIRS` | Onde estão as bibliotecas da NVIDIA, se não forem as do instalador |

Quer melhorar alguma coisa? Comece pelo [CONTRIBUTING.md](.github/CONTRIBUTING.md). Achou uma falha de segurança? Veja o [SECURITY.md](.github/SECURITY.md).

## Licença e créditos

Código aberto sob a [licença MIT](LICENSE): use, mude e distribua, mantendo o aviso de autoria. A transcrição usa o [Whisper](https://github.com/openai/whisper), da OpenAI, pelo [faster-whisper](https://github.com/SYSTRAN/faster-whisper). As vozes da reunião são separadas pelo [WeSpeaker](https://github.com/wenet-e2e/wespeaker). A lista completa, com as licenças, está em [LICENCAS-DE-TERCEIROS.md](docs/LICENCAS-DE-TERCEIROS.md).

Feito por Maurício Ribeiro.

<!-- outros-projetos -->
## Outros projetos

Todos de graça, em português e com o código aberto.

<table>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/caneta-de-tela"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/caneta-de-tela/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/caneta-de-tela/main/docs/capa-claro.png" alt="Caneta de tela: Risque, explique e copie qualquer coisa da tela."></picture></a></td>
<td width="50%"><a href="https://github.com/maauricioozy/limites-das-ias"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/limites-das-ias/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/limites-das-ias/main/docs/capa-claro.png" alt="Limites das IAs: Quanto ainda resta no Claude, no Codex e no Antigravity."></picture></a></td>
</tr>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/pagina-inteira"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/pagina-inteira/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/pagina-inteira/main/docs/capa-claro.png" alt="Página Inteira: A página toda em uma imagem só."></picture></a></td>
<td width="50%"><a href="https://github.com/maauricioozy/dublador-ao-vivo"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/dublador-ao-vivo/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/dublador-ao-vivo/main/docs/capa-claro.png" alt="Dublador ao Vivo: O vídeo fala inglês. Você ouve em português."></picture></a></td>
</tr>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/vigia-de-sites"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/vigia-de-sites/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/vigia-de-sites/main/docs/capa-claro.png" alt="Vigia de Sites: Seu site caiu? Você fica sabendo antes do cliente."></picture></a></td>
<td width="50%"><a href="https://github.com/maauricioozy/kanban-atividades"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/kanban-atividades/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/kanban-atividades/main/docs/capa-claro.png" alt="Kanban de atividades: Tudo o que você precisa fazer, em um quadro só."></picture></a></td>
</tr>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/invictus-prospect-template"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/invictus-prospect-template/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/invictus-prospect-template/main/docs/capa-claro.png" alt="Prospecção B2B (Invictus): Uma lista de empresas da cidade pronta para ligar."></picture></a></td>
<td width="50%"><a href="https://github.com/maauricioozy/negativacao-ia"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/negativacao-ia/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/negativacao-ia/main/docs/capa-claro.png" alt="Negativação IA: O termo que só gasta sai da campanha com o seu ok."></picture></a></td>
</tr>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/agent-skills-ptbr"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/agent-skills-ptbr/main/docs/capa-escuro.png"><img src="https://raw.githubusercontent.com/maauricioozy/agent-skills-ptbr/main/docs/capa-claro.png" alt="Skills em português: Métodos prontos para o seu agente trabalhar melhor."></picture></a></td>
</tr>
</table>
<!-- fim-outros-projetos -->
