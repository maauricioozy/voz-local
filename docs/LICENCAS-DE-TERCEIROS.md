# Licenças de terceiros

O código deste repositório é MIT, de Maurício Ribeiro, e não traz dentro dele nenhum programa, modelo ou fonte de outra pessoa. O instalador baixa as peças abaixo no seu computador, cada uma direto de quem a publica e com a licença dela. A letra do app é a Segoe UI, que já vem no Windows.

As versões exatas e o resumo criptográfico de cada arquivo estão em [`instalador/requirements.txt`](../instalador/requirements.txt), [`instalador/requirements-gpu.txt`](../instalador/requirements-gpu.txt) e [`voz_local/modelos.py`](../voz_local/modelos.py). Quando a peça traz o texto da licença dela, ele fica na pasta `python\Lib\site-packages` do Voz Local. Para as outras, siga o endereço da tabela.

## Modelos

| Modelo | Para quê | De quem é | Licença |
|---|---|---|---|
| [Whisper large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) e [small](https://huggingface.co/openai/whisper-small) | Entender a fala | OpenAI | [MIT](https://github.com/openai/whisper/blob/main/LICENSE) |
| [faster-whisper-large-v3-turbo](https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo) | O large-v3-turbo convertido para a placa | Mobius Labs | MIT |
| [faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small) | O small convertido para o processador | SYSTRAN | MIT |
| [wespeaker-voxceleb-resnet34-LM](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM) | Separar quem fala na reunião | Projeto WeSpeaker | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.pt-br), usado sem alteração |
| [Silero VAD](https://github.com/snakers4/silero-vad) | Achar onde há fala. Vem dentro do faster-whisper | Silero Team | MIT |
| [Qwen3-1.7B](https://huggingface.co/Qwen/Qwen3-1.7B), na [versão GGUF da Unsloth](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF) | Corrigir o texto. Só se você aceitar a correção opcional | Equipe Qwen, Alibaba Cloud | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) |

## Programas principais

| Peça | Para quê | De quem é | Licença |
|---|---|---|---|
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Rodar o Whisper | Guillaume Klein e SYSTRAN | MIT |
| [CTranslate2](https://github.com/OpenNMT/CTranslate2) | O cálculo do faster-whisper | SYSTRAN e OpenNMT | MIT |
| [Qt e PySide6](https://doc.qt.io/qtforpython-6/) (PySide6-Essentials e shiboken6) | As telas | The Qt Company | LGPL 3.0, GPL 2.0 ou GPL 3.0. Aqui vale a [LGPL 3.0](https://www.gnu.org/licenses/lgpl-3.0.html): a biblioteca fica em arquivos separados, sem alteração, e você pode trocá-la |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | Rodar o modelo das vozes e o Silero | Microsoft | MIT |
| [sounddevice](https://github.com/spatialaudio/python-sounddevice), com o [PortAudio](https://github.com/PortAudio/portaudio) dentro | Ouvir o microfone | Matthias Geier; Ross Bencina e Phil Burk | MIT |
| [comtypes](https://github.com/enthought/comtypes) | Falar com o Windows para achar o campo de texto | Thomas Heller | MIT |
| [PyAV](https://github.com/PyAV-Org/PyAV), com o [FFmpeg](https://ffmpeg.org/legal.html) dentro | Pedido pelo faster-whisper | Autores do PyAV e do FFmpeg | PyAV é BSD de 3 cláusulas. O FFmpeg que vem no pacote inclui x264 e x265, que são GPL 2.0 ou mais nova |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | Rodar o Qwen3. Só com a correção opcional | Autores do ggml | MIT. O pacote traz também o OpenMP do projeto LLVM, com licença Apache 2.0 e as exceções do LLVM |

## Só para quem tem placa NVIDIA

`nvidia-cublas-cu12` e `nvidia-cuda-nvrtc-cu12`, da NVIDIA, são programas proprietários e gratuitos, regidos pelo [contrato do CUDA Toolkit](https://docs.nvidia.com/cuda/eula/index.html). Este projeto não os distribui: o instalador baixa do pypi.org, onde a própria NVIDIA publica. Sem placa NVIDIA eles não são baixados.

O pacote do CTranslate2 traz também um arquivo do cuDNN, da NVIDIA, e um do OpenMP, da Intel.

## Peças de apoio

Entram porque alguma das peças de cima precisa delas.

| Peça | Licença |
|---|---|
| [anyio](https://github.com/agronholm/anyio) | MIT |
| [cffi](https://github.com/python-cffi/cffi) | MIT-0 |
| [click](https://github.com/pallets/click) | BSD de 3 cláusulas |
| [colorama](https://github.com/tartley/colorama) | BSD de 3 cláusulas |
| [filelock](https://github.com/tox-dev/filelock) | MIT |
| [flatbuffers](https://github.com/google/flatbuffers) | Apache 2.0 |
| [fsspec](https://github.com/fsspec/filesystem_spec) | BSD de 3 cláusulas |
| [h11](https://github.com/python-hyper/h11) | MIT |
| [hf-xet](https://github.com/huggingface/xet-core) | Apache 2.0 |
| [httpcore2 e httpx2](https://github.com/pydantic/httpx2) | BSD de 3 cláusulas |
| [huggingface-hub](https://github.com/huggingface/huggingface_hub) | Apache 2.0 |
| [idna](https://github.com/kjd/idna) | BSD de 3 cláusulas |
| [NumPy](https://github.com/numpy/numpy), com OpenBLAS dentro | BSD de 3 cláusulas |
| [packaging](https://github.com/pypa/packaging) | Apache 2.0 ou BSD de 2 cláusulas |
| [protobuf](https://github.com/protocolbuffers/protobuf) | BSD de 3 cláusulas |
| [psutil](https://github.com/giampaolo/psutil) | BSD de 3 cláusulas |
| [pycparser](https://github.com/eliben/pycparser) | BSD de 3 cláusulas |
| [PyYAML](https://github.com/yaml/pyyaml) | MIT |
| [SciPy](https://github.com/scipy/scipy), com OpenBLAS dentro | BSD de 3 cláusulas |
| [setuptools](https://github.com/pypa/setuptools) | MIT |
| [tokenizers](https://github.com/huggingface/tokenizers) | Apache 2.0 |
| [tqdm](https://github.com/tqdm/tqdm) | MPL 2.0 e MIT |
| [truststore](https://github.com/sethmlarson/truststore) | MIT |
| [typing_extensions](https://github.com/python/typing_extensions) | PSF 2.0 |

Todas permitem baixar e usar de graça, inclusive no trabalho. Se você for redistribuir o Voz Local já montado, com essas peças dentro, leia antes as licenças do Qt, do FFmpeg e da NVIDIA, que pedem mais do que um aviso de autoria.
