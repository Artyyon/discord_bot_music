# Bot de música para Discord

Bot em Python que roda no seu computador. Ele procura músicas pelo nome no YouTube, aceita links de vídeos e toca arquivos locais. Cada servidor tem sua própria fila em memória. Use Docker Compose para executar em segundo plano ou Python com um ambiente virtual para desenvolvimento.

## 1. Configure o bot no Discord

1. Abra o [Discord Developer Portal](https://discord.com/developers/applications) e use **New Application**. Se já estiver usando a versão anterior, abra o mesmo aplicativo.
2. Na aba **Bot**, ative **Message Content Intent** em **Privileged Gateway Intents**. Salve a alteração. O bot precisa desse acesso para ler comandos como `!play`.
3. Gere ou copie o token na aba **Bot**. Use **Reset Token** se precisar gerar um novo. Extraia o ZIP e preencha `.env`.

   ```dotenv
   DISCORD_TOKEN=cole_seu_token_aqui
   ```

   Se o arquivo estiver oculto ou ausente, copie `.env.example` para `.env`. Mantenha o token privado. Se estiver migrando e já tiver um token válido, copie somente o valor para o novo `.env`.

4. Na aba **Installation**, habilite **Guild Install**. Em **Install Link**, escolha **Discord Provided Link**. Nas configurações de **Guild Install**, adicione o escopo `bot` e as permissões **View Channel**, **Send Messages**, **Connect** e **Speak**.
5. Abra o link de instalação e autorize o aplicativo no servidor. Se ele já estiver instalado, confira as permissões nos canais de texto e voz.

O token é a única variável obrigatória. Não é necessário informar ID de servidor ou usar chave da API do YouTube. Ao migrar, pare a instância antiga antes de iniciar a nova.

[Guia de instalação do Discord](https://docs.discord.com/developers/quick-start/getting-started) · [Message Content Intent](https://discordpy.readthedocs.io/en/stable/ext/commands/commands.html)

## 2. Rode no seu computador

### Com Docker Compose

Instale e abra o [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) no Windows ou instale o [Docker Engine](https://docs.docker.com/engine/install/) e o [Compose](https://docs.docker.com/compose/install/linux/) no Linux. A imagem inclui Python, FFmpeg e Deno.

Na pasta extraída, execute:

```sh
docker compose up -d --build
docker compose logs -f bot
```

Aguarde o log `Conectado como ...`. Pressione Ctrl+C para sair do acompanhamento dos logs. O contêiner continua rodando.

| Operação | Comando |
| --- | --- |
| Ver estado | `docker compose ps` |
| Ver os últimos logs | `docker compose logs --tail 50 bot` |
| Parar | `docker compose stop` |
| Iniciar de novo | `docker compose up -d` |
| Aplicar mudanças no código | `docker compose up -d --build` |
| Aplicar novo token | `docker compose up -d --force-recreate` |
| Remover o contêiner e a rede | `docker compose down` |

Mantenha o PC acordado, com internet e com o Docker rodando. A tela pode apagar. No Windows, habilite **Settings → General → Start Docker Desktop when you sign in to your computer** para iniciar o Docker ao entrar na conta. A política `unless-stopped` reinicia o contêiner com o Docker se ele estava ativo. O bot não precisa de portas publicadas no Compose ou no roteador. A conexão de voz precisa de UDP de saída.

[Reinício automático no Docker](https://docs.docker.com/engine/containers/start-containers-automatically/) · [Voz no Discord](https://docs.discord.com/developers/topics/voice-connections)

### Com Python e venv

No Windows, instale as dependências do sistema com WinGet:

```powershell
winget install --id Python.Python.3.12 -e
winget install --id Gyan.FFmpeg -e
winget install --id DenoLand.Deno -e
```

Reabra o PowerShell e execute na pasta extraída:

```powershell
ffmpeg -version
deno --version
.\iniciar-venv.cmd
```

O script cria `.venv`, instala as bibliotecas e inicia o bot. Mantenha o terminal aberto. Use Ctrl+C para parar. Se o script falhar na criação do ambiente, confira se `py -3.12 --version` funciona.

No Linux ou macOS, com Python 3.12, FFmpeg e Deno disponíveis no PATH e libopus instalada:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python bot.py
```

A pasta `.venv` é gerada na sua máquina. Escolha apenas um método de execução por token.

[venv](https://docs.python.org/3.12/library/venv.html) · [FFmpeg](https://ffmpeg.org/download.html) · [Deno](https://docs.deno.com/runtime/getting_started/installation/) · [yt-dlp e os desafios JavaScript do YouTube](https://github.com/yt-dlp/yt-dlp/wiki/EJS)

## 3. Comandos

Entre em um canal de voz e digite o comando em um canal de texto ao qual o bot tenha acesso.

| Comando | O que faz |
| --- | --- |
| `!play Evidências Chitãozinho e Xororó` | Busca pelo nome e coloca o primeiro resultado do YouTube na fila. |
| `!play LINK1 LINK2` | Coloca os vídeos na fila pela ordem dos links. Você também pode enviar um comando para cada link. |
| `!play file:teste.ogg` | Toca o arquivo de teste incluído. |
| `!queue` | Mostra a faixa atual e as próximas. |
| `!stop` ou `!pause` | Pausa a faixa sem perder o ponto de reprodução nem a fila. |
| `!continue` ou `!resume` | Retoma a faixa pausada. |
| `!next` ou `!skip` | Pula a faixa atual e toca a próxima, se houver. |
| `!clear` | Limpa a fila pendente e mantém a faixa atual. |
| `!leave` ou `!disconnect` | Interrompe o áudio, limpa a fila e sai do canal. |
| `!files` | Lista os arquivos locais. |
| `!help` | Mostra os comandos disponíveis. |

Com o bot ocioso, a primeira faixa começa assim que o áudio está pronto. Durante a reprodução ou pausa, novos pedidos vão para o fim da fila. Quando chega a vez da faixa, o yt-dlp verifica os formatos e baixa o áudio temporariamente. A reprodução começa após a transferência. O bot aceita até 32 MiB por faixa do YouTube e espera até dois minutos pelo preparo. O título da faixa atual aparece após a resolução. O bot passa para a faixa seguinte quando a atual termina ou quando o vídeo falha na consulta.

Cada servidor pode manter até 100 faixas pendentes. Um comando recebe até 10 links separados por espaços. Para montar uma sequência, envie links de vídeos individuais. Um link com vídeo e parâmetro de playlist reproduz aquele vídeo. As pessoas que controlam a reprodução precisam estar no mesmo canal de voz do bot.

Para adicionar músicas próprias, coloque arquivos MP3, OGG, OPUS, WAV, FLAC, M4A ou AAC diretamente em `musicas/`. Use `!play file:nome completo.mp3`. A pasta é lida automaticamente e o Docker a monta em modo somente leitura. A fila é zerada ao reiniciar o bot.

## 4. Teste e resolva problemas

1. Use `!help` para confirmar que o bot recebe comandos.
2. Use `!play file:teste.ogg` para isolar o funcionamento do áudio local.
3. Use `!play nome da música` ou `!play` seguido por dois links reais do YouTube. Consulte `!queue`. Use faixas com duração suficiente para testar `!stop`, `!continue` e `!next`.

| Sintoma | O que conferir |
| --- | --- |
| O bot não conecta ou o log indica `PrivilegedIntentsRequired` | Ative **Message Content Intent** e reinicie. |
| Bot online, mas sem resposta a `!help` | Confira **View Channel**, **Send Messages** e **Message Content Intent**. |
| Token inválido | Confira `.env`. Se trocou o token, recrie o contêiner. |
| O bot entra, anuncia a faixa e fica mudo com `DAVE=1 pronto=False` | Recompile a imagem com o `requirements.txt` atualizado. O projeto fixa `davey==0.1.7` para manter compatibilidade com `discord.py==2.7.1`. A integração da versão 0.2.0 é tratada no [PR 10548 do discord.py](https://github.com/Rapptz/discord.py/pull/10548). |
| O bot não entra ou fica mudo | Confira **Connect**, **Speak**, volume e se sua rede permite UDP de saída. |
| yt-dlp recebe HTTP 403 | O servidor de mídia recusou a transferência. O bot testa se o formato pode ser baixado antes de escolhê-lo. Se persistir, teste outro vídeo público e confira os logs mais recentes. |
| Arquivo local funciona, vídeo falha | O YouTube pode restringir um vídeo ou endereço IP. Teste outro vídeo público. Confira o log do yt-dlp e a instalação do Deno. |
| O YouTube mudou e todos os vídeos falham | Confira as [versões do yt-dlp](https://github.com/yt-dlp/yt-dlp/releases), atualize a versão em `requirements.txt` e reinstale as dependências ou recompile a imagem. |
| O bot cai com o computador ocioso | Confira suspensão, conexão de internet e se o Docker continua ativo. |

## Estrutura do projeto

- `bot.py` contém os comandos, a fila por servidor e a reprodução por FFmpeg.
- `requirements.txt` fixa as versões das bibliotecas diretas.
- `Dockerfile` e `compose.yaml` configuram o contêiner.
- `.env` recebe o token e `.env.example` contém o modelo sem credenciais.
- `iniciar-venv.cmd` prepara e inicia o ambiente virtual no Windows.
- `musicas/teste.ogg` é um tom de seis segundos gerado para testar.
