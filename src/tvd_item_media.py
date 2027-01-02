"""Read registered videos and generate disposable, separately downloadable copies.

The only input is an already authorized task descriptor. Never pass a filename,
URL or user-supplied codec/filter option to FFmpeg.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import tempfile
import threading
import time


MAX_PIXELS = 4096 * 2304
MAX_COPY_PIXELS = 2048 * 1080
MAX_COPY_BYTES = 256 * 1024 * 1024
MAX_COPY_SECONDS = 900
MAX_OUTPUT_FRAMES = MAX_COPY_SECONDS * 60
READ_TIMEOUT = 10
COPY_TIMEOUT = 600


class MediaError(Exception):
    """Stable codes only. Raw decoder diagnostics never reach the client."""


def _fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError
        result[name] = value
    return result


@dataclass(frozen=True)
class ItemRequest:
    task: str
    src: str
    mid: int
    operation: str
    revision: str = ""

    @property
    def key(self):
        return self.task, self.src, self.mid

    @classmethod
    def parse(cls, raw):
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_fields)
        if type(body) is not dict:
            raise ValueError
        op = body.get("operation")
        keys = {"task", "src", "mid", "operation"}
        if op == "interpolate":
            keys.add("revision")
            if not isinstance(body.get("revision"), str) or not re.fullmatch(
                    r"[0-9a-f]{64}", body["revision"]):
                raise ValueError
        if (op not in ("thumbnail", "preview", "info", "interpolate")
                or body.keys() != keys or not isinstance(body["task"], str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", body["task"])
                or body["src"] not in ("频道", "评论", "channel", "comments", "cmt")
                or type(body["mid"]) is not int or not 0 < body["mid"] < 2**53):
            raise ValueError
        return cls(**body)


def _check_time(cancel, deadline):
    if cancel.is_set() or time.monotonic() >= deadline:
        raise MediaError("media_timeout")


class _Input:
    """Cap probe reads even on a huge or malformed authorized file."""
    def __init__(self, file, budget, cancel, deadline):
        self.file, self.remaining = file, budget
        self.cancel, self.deadline = cancel, deadline

    def read(self, size):
        _check_time(self.cancel, self.deadline)
        if size < 0 or size > self.remaining:
            raise MediaError("media_limit")
        chunk = self.file.read(size)
        self.remaining -= len(chunk)
        return chunk

    def seek(self, *args):
        _check_time(self.cancel, self.deadline)
        return self.file.seek(*args)

    def tell(self):
        return self.file.tell()


_automatic_copy = threading.Lock()


def scheduled_copy(folder, name, reserved, cancel):
    """Publish a completed local copy without ever replacing another file."""
    import stat
    import taskport
    if cancel.is_set():
        return "cancelled"
    try:
        from tvd_smb_task_delivery import is_local_folder
        if not is_local_folder(folder):
            return "unavailable"
        import av
        path = taskport.resolve_item_path(folder, name)
        dest = taskport.resolve_item_path(folder, path.stem + ".2x.mp4")
        if dest.name.casefold() in reserved or os.path.lexists(dest):
            return "conflict"
        if not stat.S_ISREG(path.lstat().st_mode):
            return "unavailable"
        with _automatic_copy:
            if cancel.is_set():
                return "cancelled"
            deadline = time.monotonic() + COPY_TIMEOUT
            with path.open("rb") as file:
                meta = os.fstat(file.fileno())
                if not os.path.samestat(meta, path.lstat()):
                    return "changed"
                output = CopyFile()
                try:
                    with _container(av, file, meta.st_size, True, cancel, deadline) as source:
                        video = _video(av, source)
                        if _info(source, video, meta.st_size, "")["copy_error"]:
                            return "unsupported"
                        _interpolate(av, source, video, output, cancel, deadline)
                    if output.too_large:
                        return "limit"
                    output.file.seek(0)
                    with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".tvd-",
                                                     suffix=".part", delete=False) as stage:
                        temp = stage.name
                        try:
                            while block := output.file.read(1024 * 1024):
                                _check_time(cancel, deadline)
                                stage.write(block)
                            stage.flush()
                            os.fsync(stage.fileno())
                            stage.close()
                            current = path.lstat()
                            if (not os.path.samestat(meta, current)
                                    or current.st_mtime_ns != meta.st_mtime_ns
                                    or current.st_size != meta.st_size):
                                return "changed"
                            _check_time(cancel, deadline)
                            os.link(temp, dest)
                            return "ready"
                        finally:
                            stage.close()
                            os.unlink(temp)
                finally:
                    output.close()
    except FileExistsError:
        return "conflict"
    except Exception:
        return "cancelled" if cancel.is_set() else "failed"


class CopyFile:
    """A private temporary result. No writes, renames or deletion in the task."""
    def __init__(self):
        self.file = tempfile.TemporaryFile("w+b")
        self.slot = None
        self.too_large = False

    def write(self, data):
        if self.file.tell() + len(data) > MAX_COPY_BYTES:
            self.too_large = True
            raise MediaError("media_limit")
        return self.file.write(data)

    def seek(self, *args):
        return self.file.seek(*args)

    def tell(self):
        return self.file.tell()

    def close(self):
        try:
            self.file.close()
        finally:
            if self.slot is not None:
                self.slot.release()
                self.slot = None


def _deny_external(*args):
    raise OSError("External resources disabled")


def _container(av, file, size, copy, cancel, deadline):
    _check_time(cancel, deadline)
    head = file.read(12)
    file.seek(0)
    options = {
        "protocol_whitelist": "", "max_streams": "16",
        "probesize": "2097152", "analyzeduration": "2000000",
    }
    # Force one demuxer by signature. Never auto-open a playlist, concat
    # manifest, image sequence or transport endpoint by extension.
    if head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide"):
        fmt = "mov"
        options.update(enable_drefs="0", use_absolute_path="0")
    elif head.startswith(b"\x1a\x45\xdf\xa3"):
        fmt = "matroska"
    elif head.startswith(b"RIFF") and head[8:12] == b"AVI ":
        fmt = "avi"
    else:
        raise MediaError("media_format")
    budget = 32 * 1024**2 + (size * 2 if copy else 0)
    # MP4 files can store the audio and video in separate regions. Large
    # read-ahead on every track switch can exhaust the bounded input halfway
    # through a valid copy. Keep the same byte budget and limit read-ahead.
    return av.open(
        _Input(file, budget, cancel, deadline), mode="r", format=fmt,
        buffer_size=2048 if copy and fmt == "mov" else 32768,
        container_options=options, io_open=_deny_external, timeout=5,
        options={"max_pixels": str(MAX_PIXELS), "threads": "2"})


def _video(av, source):
    video = next((v for v in source.streams.video
                  if not v.disposition & av.stream.Disposition.attached_pic), None)
    if video is None:
        raise MediaError("media_format")
    ctx = video.codec_context
    if not (0 < ctx.width <= 8192 and 0 < ctx.height <= 8192
            and ctx.width * ctx.height <= MAX_PIXELS):
        raise MediaError("media_limit")
    ctx.thread_count = 2
    return video


def _info(source, video, size, revision):
    ctx = video.codec_context
    rate = video.average_rate or video.guessed_rate
    duration = (float(video.duration * video.time_base) if video.duration is not None
                else source.duration / 1_000_000 if source.duration is not None else None)
    audio = [s.codec_context.name for s in source.streams.audio]
    container = source.format.name.split(",")[0]
    if container == "mov":
        brand = source.metadata.get("major_brand", "").strip().lower()
        container = ("QuickTime" if brand == "qt" else "3GP" if brand.startswith("3gp")
                     else "MP4" if brand.startswith(("iso", "mp4", "avc", "m4v")) else "MOV / MP4")
    elif container == "matroska":
        container = "Matroska / WebM"
    else:
        container = container.upper()
    # Never silently drop another video, attachment, subtitle or audio track.
    if (len(source.streams) != 1 + len(audio)
            or any(codec not in ("aac", "mp3") for codec in audio)
            or ctx.width % 2 or ctx.height % 2
            or ctx.pix_fmt not in ("yuv420p", "yuvj420p")):
        unavailable = "media_format"
    elif (not duration or not 0 < duration <= MAX_COPY_SECONDS
          or not rate or not 0 < rate <= 30
          or ctx.width * ctx.height > MAX_COPY_PIXELS
          or size > 4 * 1024**3):
        unavailable = "media_limit"
    else:
        unavailable = None
    return {
        "ok": True, "revision": revision, "size": size,
        "container": container, "video": ctx.name,
        "width": ctx.width, "height": ctx.height,
        "fps": round(float(rate), 4) if rate else None, "duration": duration,
        "audio": audio, "bitrate": source.bit_rate or None, "copy_error": unavailable,
    }


def _thumbnail(source, video, cancel, deadline):
    # Keep the first usable image. Only scan ahead on a near-black opening.
    # Sample densely for short clips, then every eight frames through frame 48.
    best, score = None, (-1, -1)
    decoded = 0
    for index, packet in enumerate(source.demux(video)):
        if index > 160:
            break
        _check_time(cancel, deadline)
        for frame in packet.decode():
            _check_time(cancel, deadline)
            number = decoded
            decoded += 1
            if number > 8 and number % 8:
                continue
            ratio = min(320 / max(frame.width, frame.height), 1)
            image = frame.to_image(width=max(1, round(frame.width * ratio)),
                                   height=max(1, round(frame.height * ratio)))
            if frame.rotation:
                image = image.rotate(frame.rotation, expand=True)
            histogram = image.convert("L").histogram()
            visible = sum(histogram[40:])
            # Retain a real frame even when the entire clip is dark.
            rank = visible, sum(histogram[12:])
            if rank > score:
                best, score = image, rank
            if 20 * visible >= image.width * image.height or number >= 48:
                break
        else:
            continue
        break
    if best is None:
        raise MediaError("media_format")
    jpeg = io.BytesIO()
    best.save(jpeg, format="JPEG", quality=82)
    if 0 < jpeg.tell() <= 128 * 1024:
        return jpeg.getvalue()
    raise MediaError("media_limit")


def _interpolate(av, source, video, output, cancel, deadline):
    """Blend intermediate frames with scene-change detection, remux audio."""
    rate = (video.average_rate or video.guessed_rate) * 2
    ctx = video.codec_context
    graph = av.filter.Graph()
    graph.threads = 2
    input_node = graph.add_buffer(template=video)
    blend = graph.add("framerate", f"fps={rate.numerator}/{rate.denominator}")
    sink = graph.add("buffersink")
    graph.link_nodes(input_node, blend, sink)
    graph.configure()
    frame_count = 0
    encoded = 0
    last_pts = None
    early_audio = []
    buffered = 0
    with av.open(output, "w", format="mp4") as result:
        out_video = result.add_stream("libx264", rate=rate)
        out_ctx = out_video.codec_context
        out_ctx.width, out_ctx.height = ctx.width, ctx.height
        out_ctx.pix_fmt = "yuv420p"
        out_ctx.thread_count = 2
        out_ctx.options = {"preset": "veryfast", "crf": "20"}
        if video.sample_aspect_ratio:
            out_ctx.sample_aspect_ratio = video.sample_aspect_ratio
        audio = {s.index: result.add_stream_from_template(s) for s in source.streams.audio}

        first_audio = set(audio)

        def drain(frame):
            nonlocal encoded
            input_node.push(frame)
            while True:
                _check_time(cancel, deadline)
                try:
                    generated = sink.pull()
                except (av.error.BlockingIOError, av.error.EOFError):
                    break
                encoded += 1
                if encoded > MAX_OUTPUT_FRAMES:
                    raise MediaError("media_limit")
                for packet in out_video.encode(generated):
                    result.mux(packet)

        for packet in source.demux():
            _check_time(cancel, deadline)
            if packet.stream.index == video.index:
                for frame in packet.decode():
                    if (frame.pts is None or (last_pts is not None and frame.pts <= last_pts)
                            or (frame.width, frame.height) != (ctx.width, ctx.height)):
                        raise MediaError("media_format")
                    if frame_count == 0:
                        # Muxing even the first audio packet commits the MP4
                        # header. Delay it until the frame's rotation is known.
                        if frame.rotation:
                            out_video.set_display_rotation(frame.rotation)
                        for initial in early_audio:
                            result.mux(initial)
                        early_audio.clear()
                    frame_count += 1
                    last_pts = frame.pts
                    drain(frame)
            elif packet.stream.index in audio and packet.dts is not None:
                index = packet.stream.index
                if index in first_audio:
                    first_audio.remove(index)
                    # Some MP4s shift only the first AAC PTS within its own
                    # packet. Remuxing that offset creates an edit list which
                    # trims decoded samples. Preserve real delays and pre-roll.
                    if (source.format.name.split(",")[0] == "mov"
                            and packet.stream.codec_context.name == "aac"
                            and packet.dts == packet.stream.start_time
                            and packet.pts is not None and packet.duration
                            and 0 < packet.pts - packet.dts < packet.duration):
                        packet.pts = packet.dts
                packet.stream = audio[index]
                if frame_count:
                    result.mux(packet)
                else:
                    buffered += packet.size
                    if buffered > 8 * 1024**2 or len(early_audio) >= 512:
                        raise MediaError("media_limit")
                    early_audio.append(packet)
        drain(None)
        for packet in out_video.encode():
            result.mux(packet)
        if frame_count < 2 or encoded <= frame_count:
            raise MediaError("media_format")
    output.size = output.seek(0, os.SEEK_END)
    output.seek(0)


class ItemMedia:
    def __init__(self):
        self.read_slots = threading.BoundedSemaphore(2)
        self.copy_slot = threading.BoundedSemaphore(1)
        self.secret = secrets.token_bytes(32)
        self.previews = OrderedDict()
        self.lock = threading.Lock()

    def bind(self, owner, task, preview_job):
        # The preview service independently rechecks owner, expiry, client,
        # message and document. The request cannot choose a preview job.
        if (not isinstance(task, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", task)
                or not isinstance(preview_job, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", preview_job)):
            return
        with self.lock:
            self.previews[owner, task] = preview_job
            while len(self.previews) > 64:
                self.previews.popitem(last=False)

    def _revision(self, owner, key, meta):
        data = (owner, key, meta.st_dev, meta.st_ino, meta.st_size,
                meta.st_mtime_ns, meta.st_ctime_ns)
        return hmac.new(self.secret, repr(data).encode(), hashlib.sha256).hexdigest()

    def process(self, req, owner, api, open_item, preview_image, cancel):
        copy = req.operation == "interpolate"
        slot = self.copy_slot if copy else self.read_slots
        if not slot.acquire(blocking=False):
            raise MediaError("media_busy")
        output = None
        try:
            deadline = time.monotonic() + (COPY_TIMEOUT if copy else READ_TIMEOUT)
            task = api.get_task(req.task).get("task") or {}
            items = [it for it in task.get("items", ())
                     if (it.get("src", "频道"), it.get("msg")) == (req.src, req.mid)]
            if task.get("id") != req.task or len(items) != 1:
                raise MediaError("media_missing")
            if req.operation == "preview":
                with self.lock:
                    job = self.previews.get((owner, req.task))
                if not job:
                    raise MediaError("media_missing")
                return preview_image(job, req.src, req.mid)
            if ("smb_destination" in task or items[0].get("history_only") is True
                    or items[0].get("status") not in ("done", "exists")):
                raise MediaError("media_missing")
            import av
            file, meta, name = open_item(req.key)
            with file:
                if not meta.st_size or name != items[0].get("name"):
                    raise MediaError("media_missing")
                revision = self._revision(owner, req.key, meta)
                if copy and not hmac.compare_digest(revision, req.revision):
                    raise MediaError("media_changed")
                with _container(av, file, meta.st_size, copy, cancel, deadline) as source:
                    video = _video(av, source)
                    result = _info(source, video, meta.st_size, revision)
                    if req.operation == "thumbnail":
                        result = _thumbnail(source, video, cancel, deadline)
                    elif copy:
                        if result["copy_error"]:
                            raise MediaError(result["copy_error"])
                        output = CopyFile()
                        try:
                            _interpolate(av, source, video, output, cancel, deadline)
                        finally:
                            # A failed AVIO callback can be wrapped in an encoder
                            # error while PyAV flushes the MP4 trailer.
                            if output.too_large:
                                raise MediaError("media_limit")
                            _check_time(cancel, deadline)
                        result = output
                _check_time(cancel, deadline)
                if revision != self._revision(owner, req.key, os.fstat(file.fileno())):
                    raise MediaError("media_changed")
            if copy:
                # Resolve again after a long encode. A task may have moved or
                # been deleted, even if its old open descriptor still exists.
                current, fresh, _ = open_item(req.key)
                with current:
                    if revision != self._revision(owner, req.key, fresh):
                        raise MediaError("media_changed")
                output.slot = slot
                output = slot = None  # Caller owns both the descriptor and slot.
            return result
        except MediaError:
            raise
        except ImportError:
            raise MediaError("media_unavailable") from None
        except (FileNotFoundError, PermissionError):
            raise MediaError("media_missing") from None
        except Exception:
            raise MediaError("media_format") from None
        finally:
            try:
                if output is not None:
                    output.close()
            finally:
                if slot is not None:
                    slot.release()
