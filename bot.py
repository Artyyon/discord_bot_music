import asyncio
import io
import logging
import os
import re
import shutil
from tempfile import TemporaryDirectory
from threading import Event
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import discord
from discord.ext import commands
from dotenv import load_dotenv
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadCancelled

ROOT = Path(__file__).resolve().parent
MUSIC_DIR = ROOT / "musicas"
EXTENSIONS = {".mp3", ".ogg", ".opus", ".wav", ".flac", ".m4a", ".aac"}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
LOG = logging.getLogger("music_bot")
QUEUE_LIMIT = 100
MAX_AUDIO_SIZE = 32 * 1024 * 1024


@dataclass
class Track:
    label: str
    target: str
    local: bool = False


@dataclass
class Player:
    queue: deque[Track] = field(default_factory=deque)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    voice: discord.VoiceClient | None = None
    task: asyncio.Task | None = None
    current: Track | None = None
    finished: asyncio.Event | None = None
    text_channel: discord.abc.Messageable | None = None


intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(
    command_prefix="!", case_insensitive=True, help_command=None,
    intents=intents, allowed_mentions=discord.AllowedMentions.none(),
)
players: dict[int, Player] = {}


class RequestError(commands.CommandError):
    pass


def local_files():
    return sorted(
        (path for path in MUSIC_DIR.iterdir()
         if path.suffix.lower() in EXTENSIONS and path.is_file() and not path.is_symlink()),
        key=lambda path: path.name.casefold(),
    )


def parse_request(value: str) -> list[Track]:
    value = value.strip()
    if not value:
        raise RequestError("Use `!play nome da música` ou `!play link1 link2`.")

    name = value.removeprefix("file:").strip().strip('"')
    path = next((item for item in local_files() if item.name.casefold() == name.casefold()), None)
    if path:
        return [Track(path.name, str(path), local=True)]
    if value.startswith("file:"):
        raise RequestError("Arquivo ausente. Consulte `!files`.")

    if "://" not in value:
        return [Track(value, f"ytsearch1:{value}")]

    links = [word.strip("<>") for word in value.split()]
    if len(links) > 10:
        raise RequestError("Envie até 10 links por comando.")
    tracks = []
    for link in links:
        try:
            parsed = urlsplit(link)
            host = parsed.netloc.lower()
            if parsed.scheme != "https" or host not in YOUTUBE_HOSTS:
                raise ValueError
            parts = parsed.path.strip("/").split("/")
            if host == "youtu.be" and len(parts) == 1:
                video_id = parts[0]
            elif parts == ["watch"]:
                video_id = parse_qs(parsed.query).get("v", [""])[0]
            elif len(parts) == 2 and parts[0] in {"shorts", "live", "embed"}:
                video_id = parts[1]
            else:
                raise ValueError
            if not VIDEO_ID.fullmatch(video_id):
                raise ValueError
        except ValueError:
            raise RequestError("Envie links HTTPS de vídeos do YouTube, separados por espaços.") from None
        tracks.append(Track(link, f"https://www.youtube.com/watch?v={video_id}"))
    return tracks


def resolve(track: Track, cancelled: Event) -> tuple[str, str | bytes]:
    if track.local:
        path = Path(track.target)
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(path.name)
        return track.label, track.target

    def check_cancelled(_progress):
        if cancelled.is_set():
            raise DownloadCancelled("Faixa pulada ou tempo esgotado.")

    options = {
        "quiet": True,
        "noplaylist": True,
        "format": "bestaudio[protocol=https]/bestaudio",
        "socket_timeout": 12,
        "retries": 1,
        "extractor_retries": 1,
        "extract_flat": "in_playlist",
        "playlistend": 1,
        "allowed_extractors": ["youtube", "youtube:search"],
        "max_filesize": MAX_AUDIO_SIZE,
        "progress_hooks": [check_cancelled],
    }
    with TemporaryDirectory(prefix="discord-music-") as folder:
        options["outtmpl"] = str(Path(folder) / "track.%(ext)s")
        target = track.target
        if target.startswith("ytsearch1:"):
            with YoutubeDL(options) as search:
                info = search.extract_info(target, download=False)
                entry = next((item for item in (info or {}).get("entries", []) if item), None)
            if not entry or not VIDEO_ID.fullmatch(str(entry.get("id") or "")):
                raise ValueError("Nenhum vídeo encontrado.")
            target = f"https://www.youtube.com/watch?v={entry['id']}"

        check_cancelled(None)
        options["check_formats"] = "selected"
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(target, download=True)
            if not info:
                raise ValueError("A faixa não está disponível.")
            path = Path(downloader.prepare_filename(info))
        if not path.is_file():
            raise ValueError("O áudio não foi baixado ou ultrapassou o limite de 32 MiB.")
        with path.open("rb") as audio:
            data = audio.read(MAX_AUDIO_SIZE + 1)
        if not data or len(data) > MAX_AUDIO_SIZE:
            raise ValueError("O áudio está vazio ou ultrapassou o limite de 32 MiB.")
        return info.get("title") or track.label, data


def display(label: str, limit: int = 140) -> str:
    return discord.utils.escape_markdown(" ".join(label.split())[:limit])


async def announce(channel, text: str) -> None:
    if channel:
        try:
            await channel.send(text)
        except discord.HTTPException:
            LOG.warning("Não foi possível enviar mensagem no canal %s.", channel)


async def resolve_until_skipped(track: Track, finished: asyncio.Event):
    cancelled = Event()
    lookup = asyncio.create_task(asyncio.to_thread(resolve, track, cancelled))
    skip_signal = asyncio.create_task(finished.wait())
    try:
        done, _ = await asyncio.wait(
            {lookup, skip_signal}, timeout=120, return_when=asyncio.FIRST_COMPLETED,
        )
        if finished.is_set():
            return None
        if lookup not in done:
            raise TimeoutError("Tempo de consulta da faixa excedido.")
        return lookup.result()
    finally:
        cancelled.set()
        for task in (lookup, skip_signal):
            task.cancel()
        await asyncio.gather(lookup, skip_signal, return_exceptions=True)


async def play_queue(player: Player) -> None:
    loop = asyncio.get_running_loop()
    try:
        while player.queue and player.voice and player.voice.is_connected():
            track = player.queue.popleft()
            player.current = track
            finished = asyncio.Event()
            player.finished = finished
            try:
                result = await resolve_until_skipped(track, finished)
                if result is None or finished.is_set():
                    continue
                title, audio = result
                track.label = title
                from_memory = isinstance(audio, bytes)
                source = discord.FFmpegPCMAudio(
                    io.BytesIO(audio) if from_memory else audio,
                    pipe=from_memory,
                    options="-map 0:a:0",
                )

                playback_errors = []

                def complete(error, done, errors):
                    if error:
                        errors.append(error)
                    done.set()

                def after(error, done=finished, errors=playback_errors):
                    loop.call_soon_threadsafe(complete, error, done, errors)

                try:
                    voice = player.voice
                    voice_state = voice.guild.me.voice
                    transport = voice._connection
                    LOG.info(
                        "Iniciando áudio PCM: DAVE=%s pronto=%s; mudo=%s, auto-mudo=%s, suprimido=%s.",
                        transport.dave_protocol_version,
                        transport.can_encrypt,
                        getattr(voice_state, "mute", None),
                        getattr(voice_state, "self_mute", None),
                        getattr(voice_state, "suppress", None),
                    )
                    voice.play(source, after=after)
                except Exception:
                    source.cleanup()
                    raise
                await announce(player.text_channel, f"Tocando **{display(title)}**.")
                await finished.wait()
                if playback_errors:
                    LOG.error("Falha no áudio: %s", playback_errors[0])
                    await announce(player.text_channel, f"O áudio de **{display(title)}** falhou ao reproduzir.")
            except Exception:
                LOG.exception("Falha ao reproduzir uma faixa.")
                if not finished.is_set():
                    await announce(player.text_channel, f"Não consegui tocar **{display(track.label)}**.")
            finally:
                player.current = None
                player.finished = None
    finally:
        player.task = None


def member_channel(ctx):
    state = ctx.author.voice
    if not state or not isinstance(state.channel, discord.VoiceChannel):
        raise RequestError("Entre em um canal de voz primeiro.")
    return state.channel


def require_same_channel(ctx, player):
    if not player.voice or not player.voice.is_connected() or player.voice.channel != member_channel(ctx):
        raise RequestError("Entre no mesmo canal de voz do bot.")


@bot.command()
@commands.guild_only()
async def play(ctx, *, request: str = ""):
    """Adiciona um nome, um arquivo local ou até dez links à fila."""
    channel = member_channel(ctx)
    tracks = parse_request(request)
    player = players.setdefault(ctx.guild.id, Player())
    async with player.lock:
        if member_channel(ctx) != channel:
            raise RequestError("Seu canal de voz mudou. Envie o comando novamente.")
        if player.voice and player.voice.is_connected():
            require_same_channel(ctx, player)
        else:
            player.voice = await channel.connect(timeout=20, self_deaf=True)
        if len(player.queue) + len(tracks) > QUEUE_LIMIT:
            raise RequestError(f"A fila comporta até {QUEUE_LIMIT} faixas pendentes.")
        player.text_channel = ctx.channel
        player.queue.extend(tracks)
        if player.task is None:
            player.task = asyncio.create_task(play_queue(player))
    await ctx.send(f"Adicionei {len(tracks)} faixa(s) à sequência.")


@bot.command(aliases=["pause"])
@commands.guild_only()
async def stop(ctx):
    """Pausa a faixa atual e mantém a fila."""
    player = players.get(ctx.guild.id)
    if not player:
        raise RequestError("Nenhuma faixa tocando.")
    async with player.lock:
        require_same_channel(ctx, player)
        if not player.voice.is_playing():
            raise RequestError("Nenhuma faixa tocando neste momento.")
        player.voice.pause()
    await ctx.send("Áudio pausado. Use `!continue` para voltar.")


@bot.command(name="continue", aliases=["resume"])
@commands.guild_only()
async def resume(ctx):
    """Retoma a faixa pausada."""
    player = players.get(ctx.guild.id)
    if not player:
        raise RequestError("Nenhuma faixa pausada.")
    async with player.lock:
        require_same_channel(ctx, player)
        if not player.voice.is_paused():
            raise RequestError("Nenhuma faixa pausada.")
        player.voice.resume()
    await ctx.send("Áudio retomado.")


@bot.command(name="next", aliases=["skip"])
@commands.guild_only()
async def skip(ctx):
    """Pula a faixa atual, inclusive quando estiver pausada."""
    player = players.get(ctx.guild.id)
    if not player:
        raise RequestError("Nenhuma faixa para pular.")
    async with player.lock:
        require_same_channel(ctx, player)
        if not player.finished:
            raise RequestError("Nenhuma faixa para pular.")
        player.voice.stop()
        player.finished.set()
    await ctx.send("Faixa pulada.")


@bot.command()
@commands.guild_only()
async def queue(ctx):
    """Mostra a faixa atual e as próximas."""
    player = players.get(ctx.guild.id)
    if not player:
        await ctx.send("A fila está vazia.")
        return
    pending = list(player.queue)
    current = display(player.current.label) if player.current else "nenhuma"
    state = " (pausada)" if player.voice and player.voice.is_paused() else ""
    lines = [f"**Atual:** {current}{state}"]
    lines.extend(f"{index}. {display(track.label)}" for index, track in enumerate(pending[:8], 1))
    if not pending:
        lines.append("Nenhuma faixa esperando.")
    elif len(pending) > 8:
        lines.append(f"Mais {len(pending) - 8} faixa(s) na fila.")
    await ctx.send("\n".join(lines))


@bot.command()
@commands.guild_only()
async def clear(ctx):
    """Limpa as faixas pendentes e mantém a atual."""
    player = players.get(ctx.guild.id)
    if not player:
        raise RequestError("A fila está vazia.")
    async with player.lock:
        require_same_channel(ctx, player)
        player.queue.clear()
    await ctx.send("Fila limpa. A faixa atual foi mantida.")


async def reset(player: Player) -> None:
    player.queue.clear()
    if player.task:
        player.task.cancel()
        await asyncio.gather(player.task, return_exceptions=True)
        player.task = None
    if player.voice:
        await player.voice.disconnect(force=True)
        player.voice = None


@bot.command(aliases=["disconnect"])
@commands.guild_only()
async def leave(ctx):
    """Para a reprodução, limpa a fila e desconecta."""
    player = players.get(ctx.guild.id)
    if not player:
        raise RequestError("O bot está fora do canal de voz.")
    async with player.lock:
        require_same_channel(ctx, player)
        await reset(player)
    await ctx.send("Saí do canal de voz e limpei a fila.")


@bot.command()
@commands.guild_only()
async def files(ctx):
    """Lista os arquivos locais."""
    names = local_files()
    if not names:
        await ctx.send("A pasta musicas está vazia.")
        return
    lines = ["**Arquivos locais**", *(f"• {display(path.name)}" for path in names[:8])]
    if len(names) > 8:
        lines.append(f"Mais {len(names) - 8} arquivo(s). Use o nome completo em `!play file:`.")
    await ctx.send("\n".join(lines))


@bot.command(name="help")
@commands.guild_only()
async def show_help(ctx):
    """Lista os comandos."""
    lines = [f"`!{command.name}` — {command.short_doc}" for command in sorted(bot.commands, key=lambda c: c.name)]
    await ctx.send("\n".join(lines))


@bot.event
async def on_voice_state_update(member, before, after):
    if not bot.user or member.id != bot.user.id or after.channel is not None:
        return
    player = players.get(member.guild.id)
    if player:
        async with player.lock:
            if player.voice and not player.voice.is_connected():
                await reset(player)


@bot.event
async def on_guild_remove(guild):
    player = players.pop(guild.id, None)
    if player:
        async with player.lock:
            await reset(player)


@bot.event
async def on_ready():
    LOG.info("Conectado como %s em %d servidor(es).", bot.user, len(bot.guilds))


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.NoPrivateMessage):
        await ctx.send("Use o comando em um servidor.")
    elif isinstance(error, RequestError):
        await ctx.send(str(error))
    else:
        LOG.error("Falha em %s", ctx.command, exc_info=error)
        await ctx.send("O comando falhou. Confira o terminal ou os logs do Docker.")


def main():
    load_dotenv(ROOT / ".env")
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("Preencha DISCORD_TOKEN no arquivo .env.")
    for program in ("ffmpeg", "deno"):
        if not shutil.which(program):
            raise SystemExit(f"{program} não encontrado no PATH. Consulte o README.")
    MUSIC_DIR.mkdir(exist_ok=True)
    bot.run(token, root_logger=True)


if __name__ == "__main__":
    main()
