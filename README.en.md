<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/cover-dark.png">
    <img src="docs/cover-light.png" alt="Voz Local. Speak. The text shows up where your cursor is.">
  </picture>
</p>

Dictation and meeting transcription in Portuguese, done **on your own computer**. It is for people who write a lot and would rather talk, with no subscription and without sending their voice to the internet.

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0f7b6c?style=flat-square" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/Windows-141416?style=flat-square" alt="Windows">
  <a href="https://github.com/maauricioozy/voz-local/releases/latest"><img src="https://img.shields.io/github/v/release/maauricioozy/voz-local?style=flat-square&label=version&color=0f7b6c" alt="Latest version"></a>
  <a href="https://github.com/maauricioozy/voz-local/actions/workflows/testes.yml"><img src="https://img.shields.io/github/actions/workflow/status/maauricioozy/voz-local/testes.yml?branch=main&style=flat-square&label=tests&color=0f7b6c" alt="Test status"></a>
</p>

**[Download](https://github.com/maauricioozy/voz-local/releases/latest/download/voz-local.zip)** · **[Install](#install)** · **[How to use](#how-to-use)** · **[Português](README.md)**

<p align="center">
  <img src="docs/demo.gif" alt="Ctrl and Alt are held down, the indicator moves with the voice and shows the words. On release, the whole message lands in the field.">
</p>

<p align="center"><sub>The indicator, the words and the timing come from the app, recorded on a computer with an NVIDIA card. The voice is synthetic, and the message window was drawn for the demo.</sub></p>

> [!NOTE]
> The app is in Brazilian Portuguese only, and it was built and tuned for Portuguese speech. This page explains every screen in English.

## What it does

### Writes where your cursor is

Click a text field, hold `Ctrl` + `Alt`, speak and let go. The text goes in with punctuation and accents. If the field refuses it, it stays in the app window for you to copy.

<img src="docs/telas/ditado.png" alt="Ditado (dictation) tab with the text ready to review and the buttons to copy it or to record for review.">

### Shows that it is listening

An indicator moves with your voice and shows the words while you talk. There are 11 styles, and a small bar on the edge of the screen reminds you that the app is on.

<img src="docs/telas/indicadores.png" alt="The 11 indicator styles and the bar on the edge of the screen, in jade green.">

### Learns your names

Add people, brands and terms from your work. The dictionary hints them to the model and replaces the misspellings you list. Text shortcuts go further: you say one word and a whole text goes in.

<img src="docs/telas/dicionario.png" alt="Dicionário (dictionary) tab with made-up terms, their alternative spellings and how often each one was used.">

### Transcribes the whole meeting

The app records your microphone and the computer's sound, tells the voices apart and gives you a [text file](docs/exemplo-de-ata.md) with the time and who spoke.

<img src="docs/telas/ata.png" alt="Transcript of a sample meeting, with times, Você (you), Participante A and Participante B.">

> [!NOTE]
> Check it before you use it. This sample, made with synthetic voices, is exactly what the app produced. At 00:00:51 the line was "Monto, sim" ("Yes, I'll put it together"), and it wrote "Manto, sim" ("Cloak, yes").

### Uses the power your computer has

With an NVIDIA graphics card with 4 GB or more, it runs the large model (a model is the trained file that turns voice into text). Without one, it uses a smaller model on the processor and tells you it is slower and makes more mistakes.

<img src="docs/telas/configuracoes.png" alt="Configurações (settings) tab with microphone, choice between card and processor, and shortcuts.">

From the moment you release the shortcut until the text is ready:

| Length of speech | With an NVIDIA card | Processor only |
|---|---|---|
| 13 seconds | 0.6 s | 2.3 s |
| 26 seconds | 0.4 s | 2.6 s |
| 49 seconds | 1.0 s | 4.4 s |

<sub>Measured on one computer (Ryzen 5 7600X and RTX 4070), with a synthetic Windows voice and live text turned on. Each number is the slowest of two or three runs. With other programs taking up almost all of the processor, the same recordings took 1.1 to 2.4 s with a card and 3.8 to 10.5 s without one.</sub>

### Adjusts to your voice

In **Calibrar voz** (calibrate voice) you read 19 sentences, in about 5 minutes. The app tries settings with your voice and your microphone and only suggests a change if the result gets better.

<img src="docs/telas/calibrar-voz.png" alt="Calibration window on the first of 19 sentences.">

And more: hands-free dictation, spoken punctuation, computer volume that goes down while you dictate, and usage statistics.

## Install

You need 64-bit Windows 11 and an internet connection while installing. You do not need an administrator password.

| Your computer | Downloads | Disk space |
|---|---|---|
| With an NVIDIA card | 2.5 GB | 3.3 GB |
| Without an NVIDIA card | 0.7 GB | 1.2 GB |
| Text corrector, optional | 1.1 GB more | 1.2 GB more |

1. Download [voz-local.zip](https://github.com/maauricioozy/voz-local/releases/latest/download/voz-local.zip).
2. Right-click the file, open **Properties**, tick **Unblock** and click **OK**. Windows tends to stop installers that come from the internet without a paid digital signature, and this step tells it that you trust the file.
3. Right-click it again, choose **Extract All** and open the folder that appears.
4. Double-click **INSTALAR** (install).
5. Read what the black window says. It lists the size of everything before downloading and only starts after your answer. When in doubt, press `Enter`; to answer yes, type `S`.

When it says **Tudo certo** (all set), Voz Local opens and stays next to the clock. You can delete the folder and the `.zip`: the program has already moved to its own place.

> [!NOTE]
> The app is written in Python, a free language. If it is missing, the window explains it and asks whether it may install it through winget, the program installer that comes with Windows.

### Update and uninstall

- **Update:** download the new version and repeat the steps. Dictionary, settings and transcripts stay, and what was already downloaded is not downloaded again.
- **Uninstall:** Start menu, **Desinstalar Voz Local**. It asks before removing the program and the models, and only deletes your data if you type APAGAR (delete). Meeting transcripts stay in your Documents folder.

## How to use

| You want to | Do this |
|---|---|
| Dictate into another program | Click the field, hold `Ctrl` + `Alt`, speak and let go |
| Cancel | `Esc` |
| Dictate without holding anything | Tap `Ctrl` + `Win`, the ones on the left side. Tap again to finish |
| Paste the last text again | `Alt` + `Shift` + `V` |
| Speak and review first | **Ditado** tab, **Gravar para revisar** |
| Teach it a name | **Dicionário** tab, **Adicionar** |
| Transcribe a meeting | **Reuniões** tab, **Iniciar gravação da reunião**. At the end, **Parar e transcrever** |
| Replace "Participante A" with a name | **Reuniões** tab, **Nomear participantes** |
| Fix what you typed | Tap `Ctrl` + `Shift` + `Win`, the ones on the left side. Needs the optional corrector |
| Speak the punctuation | **Configurações** tab, turn on **Pontuação falada** and say "vírgula" (comma) or "nova linha" (new line) |
| Change the shortcut or the indicator | **Configurações** tab |

See a `?` next to an option? Hover over it to read what the option does, in Portuguese.

<img src="docs/telas/reunioes.png" alt="Reuniões (meetings) tab with name, platform, transcript folder and the button that starts recording.">

> [!IMPORTANT]
> Tell the people in the meeting that you are going to record and transcribe it.

## Privacy

- Transcription happens on your computer. There is no sign-up, no account and no statistics sent anywhere.
- Once installed, the app does not use the internet. A lock inside it refuses connections made by the Python code. It is not a firewall: it does not watch other programs.
- The installer is what uses the internet: to download supporting packages from pypi.org, the models from huggingface.co and, if you want the corrector, a program from github.com.
- Dictation audio stays in memory only and is gone when you finish.
- Meeting audio stays on your computer until the transcript is done and is then deleted, unless you tick **Guardar também o áudio (WAV)** (keep the audio too).
- Calibration recordings stay on your computer until you click **Apagar gravações** (delete recordings).
- History is off by default. When on, it keeps up to 200 dictations for 7 days. Usage numbers are on and hold only counts and times, no text.
- The app looks at the keyboard only to recognize its shortcuts and never records what you type. [SECURITY.md](.github/SECURITY.md) shows how, in Portuguese.
- Password fields are never read. In other fields, the app may read the field in memory, for a moment, to check that the text went in. Two options that are off by default read for longer, and the **Histórico** tab, under **Privacidade**, explains each case.
- Dictionary, settings and history live in `%LOCALAPPDATA%\Voz Local`. Transcripts live in `Documents\Voz Local\Reuniões`.

<img src="docs/telas/historico.png" alt="Histórico (history) tab with six sample dictations and the statistics and privacy tabs.">

## Limits

What it does not do:

- It does not run on Mac, Linux or phones.
- It does not summarize the meeting: it gives you what was said, with time and speaker.
- It does not get everything right. Names, numbers and quiet speech need checking, and telling voices apart is an estimate.
- AMD and Intel graphics cards do not speed it up: on those computers it uses the processor.
- Each dictation goes up to 5 minutes. Then it stops by itself and transcribes what it heard.
- The optional corrector is not instant. It took about 3 seconds per message with a card and 4 to 7 without one. The first time, or on a busy computer, it took up to 47. After 1 minute it gives up and fixes only the most common accents.

What was not tested:

- It was installed and measured on a single computer, with Windows 11, a Ryzen 5 7600X, 32 GB of memory and an RTX 4070. Windows 10, older NVIDIA cards and simpler computers were not tested.
- Times and accuracy were measured with a synthetic voice. Accents, noise and poor microphones were not measured.
- A real microphone and capturing the sound of a call were not tested in this public version. Dictation, meeting transcription and voice separation were tested with recorded audio.
- Text entry was tested with simulated fields. Each program handles text in its own way, and there may be differences.
- The way Windows blocks downloaded files, and installing Python on a computer that never had it, were not tested.

## Common questions

<details>
<summary><b>Do I need to know how to code?</b></summary>

No. You download, extract and double-click.
</details>

<details>
<summary><b>Windows did not let me open the installer.</b></summary>

Step 2 is missing. Delete the extracted folder, go back to the ZIP file, tick **Unblock** in **Properties** and extract it again.
</details>

<details>
<summary><b>It is slow. What can I do?</b></summary>

In Configurações, turn off **Mostrar o texto enquanto fala** (show the text while speaking). Without an NVIDIA card, that live text competes with the final transcription for the processor. Closing heavy programs also helps.
</details>

<details>
<summary><b>Ctrl + Alt opens a menu in the program I use.</b></summary>

Change the shortcut in Configurações, **Gravar ditado**. The `F8` key is a good choice: you hold it the same way.
</details>

<details>
<summary><b>The text did not go into the field. Did I lose it?</b></summary>

No. It stays in the Ditado tab and is also copied: just press `Ctrl` + `V`. If you do not want that copy, turn off **Copiar o ditado completo se a inserção falhar** in Configurações.
</details>

<details>
<summary><b>Does it work with Zoom, Meet and Teams?</b></summary>

The app records the sound coming out of the computer, so it does not depend on the calling program. For those three, it also tries to notice when a call starts, to suggest recording, and when it ends, to stop by itself.
</details>

<details>
<summary><b>Does it understand other languages?</b></summary>

It was built and tuned for Brazilian Portuguese. Other languages were not tested.
</details>

<details>
<summary><b>Why is there no .exe?</b></summary>

Windows often blocks an `.exe` that has no paid digital signature. With **INSTALAR.cmd**, you can open the file in Notepad and read what it does before running it.
</details>

## For developers

Python 3.11 to 3.14, PySide6 for the window and faster-whisper for transcription.

```text
voz_local/     the app: window, recording, transcription, dictionary, meetings and indicators
instalador/    install, uninstall and the hash-locked package lists
tests/         rules, screens and installer; instalado.py opens the installed app
tools/         makes the icon, the photos and the GIF on this page
docs/          images, sample transcript and third-party licenses
```

### Run and test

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

The tests do not open the microphone, do not use the graphics card and do not touch the Voz Local you use. To open the app from source, run **INSTALAR.cmd** once, to get the models, and then `.venv\Scripts\python -m voz_local.app`. To use the NVIDIA card that way, also install `instalador\requirements-gpu.txt`.

| Variable | What it is for |
|---|---|
| `VOZ_LOCAL_HOME` | Another folder for settings, dictionary and history |
| `VOZ_LOCAL_MODELOS` | Another folder for the models |
| `VOZ_LOCAL_PROGRAMA` | Another folder for the program, when installing |
| `VOZ_LOCAL_CUDA_DIRS` | Where the NVIDIA libraries are, if not the installer's |

Want to improve something? Start with [CONTRIBUTING.md](.github/CONTRIBUTING.md). Found a security problem? See [SECURITY.md](.github/SECURITY.md).

## License and credits

Open source under the [MIT license](LICENSE): use it, change it and share it, keeping the copyright notice. Transcription uses OpenAI's [Whisper](https://github.com/openai/whisper) through [faster-whisper](https://github.com/SYSTRAN/faster-whisper). Meeting voices are told apart by [WeSpeaker](https://github.com/wenet-e2e/wespeaker). The full list, with licenses, is in [LICENCAS-DE-TERCEIROS.md](docs/LICENCAS-DE-TERCEIROS.md).

Made by Maurício Ribeiro.

<!-- outros-projetos -->
## Other projects

All free and open source. The apps speak Portuguese.

<table>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/caneta-de-tela"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/caneta-de-tela/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/caneta-de-tela/main/docs/cover-light.png" alt="Caneta de tela: Draw, explain and copy anything on your screen."></picture></a></td>
<td width="50%"><a href="https://github.com/maauricioozy/limites-das-ias"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/limites-das-ias/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/limites-das-ias/main/docs/cover-light.png" alt="Limites das IAs: How much is left on Claude, Codex and Antigravity."></picture></a></td>
</tr>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/pagina-inteira"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/pagina-inteira/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/pagina-inteira/main/docs/cover-light.png" alt="Página Inteira: The whole page in one single image."></picture></a></td>
<td width="50%"><a href="https://github.com/maauricioozy/dublador-ao-vivo"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/dublador-ao-vivo/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/dublador-ao-vivo/main/docs/cover-light.png" alt="Dublador ao Vivo: The video speaks English. You hear Portuguese."></picture></a></td>
</tr>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/vigia-de-sites"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/vigia-de-sites/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/vigia-de-sites/main/docs/cover-light.png" alt="Vigia de Sites: Site down? You find out before your customers."></picture></a></td>
<td width="50%"><a href="https://github.com/maauricioozy/kanban-atividades"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/kanban-atividades/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/kanban-atividades/main/docs/cover-light.png" alt="Kanban de atividades: Everything you need to do, on one single board."></picture></a></td>
</tr>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/invictus-prospect-template"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/invictus-prospect-template/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/invictus-prospect-template/main/docs/cover-light.png" alt="Prospecção B2B (Invictus): A list of local businesses, ready to call."></picture></a></td>
<td width="50%"><a href="https://github.com/maauricioozy/negativacao-ia"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/negativacao-ia/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/negativacao-ia/main/docs/cover-light.png" alt="Negativação IA: Wasteful search terms leave your ads with your ok."></picture></a></td>
</tr>
<tr>
<td width="50%"><a href="https://github.com/maauricioozy/agent-skills-ptbr"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/maauricioozy/agent-skills-ptbr/main/docs/cover-dark.png"><img src="https://raw.githubusercontent.com/maauricioozy/agent-skills-ptbr/main/docs/cover-light.png" alt="Skills em português: Ready-made methods that help your agent work better."></picture></a></td>
</tr>
</table>
<!-- fim-outros-projetos -->
