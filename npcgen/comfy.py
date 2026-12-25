"""Minimal ComfyUI HTTP client plus the built-in graph builders (MOSS-Image, SenseNova U1.6, Ming Image 0.2 Design)."""
import errno
import hashlib
import http.client
import json
import os
import pathlib
import socket
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
import urllib.error
import urllib.parse
import urllib.request

# MOSS-Image (Apache-2.0, see NOTICE.md). One 5B checkpoint draws and, with the edit LoRA, edits; the text encoder is a
# Qwen3.5-9B and the VAE is FLUX.2 small. The two graphs mirror the ComfyUI "MOSS-Image: Text to Image" and
# "MOSS-Image: Image Edit" templates, transcribed to the same node ids and settings.
DEFAULT_MODELS = {
    "unet": "moss_image_sft_int8_convrot.safetensors",
    "clip": "qwen3.5_9b_w4a8_gptq.safetensors",
    "vae": "flux2-vae_small.safetensors",
    "edit_lora": "moss_image_edit_lora_rank_64_bf16.safetensors",
}

# MOSS-Image sampling: the templates' own values (the t2i template trades the official 50 steps / cfg 3 for 25 / 2.5).
MOSS_STEPS = 25
MOSS_CFG = 2.5
MOSS_EDIT_STEPS = 30
MOSS_EDIT_CFG = 4.0
MOSS_EDIT_FORMAT = "Moss-Image-Edit"   # the layout the edit LoRA was trained with; any other value drifts identity
MOSS_SLG_LAYERS = "22"                 # skip-layer guidance on the negative branch, the layer the templates ship


class ComfyError(RuntimeError):
    code = None         # a machine-readable reason where one is known (comfy_down, comfy_busy...: npcgen/jobs.py failure_code)


class ComfyUnreachable(ComfyError):
    """ComfyUI did not answer. `busy` is true when the connection was made and then no answer came in time (it is alive, and most likely in the middle of heavy work), false when
    nothing is listening (it is closed, or starting). `detail` is the system's own words for it, such as Windows' "[WinError
    10061] No connection could be made because the target machine actively refused it": it goes to the log when a job fails
    on it, and stays out of the message the page shows (the RTX 5070 laptop, 2026-12-06)."""

    def __init__(self, message, busy=False, detail=None):
        super().__init__(message)
        self.busy = busy
        self.detail = detail
        self.code = "comfy_busy" if busy else "comfy_down"


class ComfyStopped(ComfyError):
    """The connection closed in the middle of ComfyUI's answer: its process ended (a crash, or out of memory) or was closed.
    Not a blip to wait out, unlike a ComfyUI that does not answer at all, and every later step would meet the same."""
    code = "comfy_down"


class Cancelled(Exception):
    pass


class LockBusy(ComfyError):
    code = "comfy_busy"


# How long a job waits for another user of the same ComfyUI (another job, another NPC Forge, a test run) to finish before
# the step fails with a message naming it. A picture takes under a minute and the longest ComfyUI graph about 20 minutes, so
# half an hour is a wait that something has gone wrong with; waiting for ever just hid it (a step "running" for two hours).
LOCK_WAIT_SECONDS = 30 * 60
_DEFAULT_WAIT = object()

# How long the polls of a graph that is running may go unanswered before the wait gives up. ComfyUI in the middle of heavy work (a mesh made on the GPU, a model read from disk) can stop
# answering HTTP for minutes while the graph goes on and finishes: giving up at once lost the finished model (it stayed in ComfyUI's output folder, never seen by the job). A refused connection
# (nothing is listening) is given far less: that is ComfyUI closed or starting, and its graph is gone either way.
BUSY_SILENCE_SECONDS, DOWN_SILENCE_SECONDS = 15 * 60, 30
# How often a wait asks whether a prompt that has not finished can still finish: whether it is still queued or running, and
# whether ComfyUI's prompt worker is still alive. On the RTX 5070 (2026-12-04) the worker thread died on an error while the
# queue went on listing the prompt as running, and NPC Forge waited out the job's whole time limit (an hour for 3D).
LIVENESS_SECONDS = 10
DROPPED = ("ComfyUI no longer has this job: it is not queued, not running and not finished (ComfyUI may have been restarted). "
           "Try again.")
WORKER_DIED = ("ComfyUI's worker stopped with an error while this job was waiting or running, so it will never finish: "
               "ComfyUI's console or log shows the error. Restart ComfyUI, then try again.")
STOPPED = ("ComfyUI stopped while it was working on this: the connection to it closed in the middle of an answer. ComfyUI's "
           "console or log shows why (often it ran out of memory). Start ComfyUI again, then try again.")


def beat(cancel, note=None):
    """Tell whoever owns this cancel flag that the wait using it is still alive, and what it waits for (a job's flag shows
    it on the running step; any other Event has no `beat` and is left alone)."""
    signal = getattr(cancel, "beat", None)
    if signal is not None:
        signal(note)


def tell(cancel, note):
    """Leave a sentence on the running step for good, where a beat's note goes away again (a job's flag adds it to the
    step's note; any other Event has no `tell` and is left alone)."""
    signal = getattr(cancel, "tell", None)
    if signal is not None:
        signal(note)


class _EndpointOperationLock:
    """A re-entrant lock shared by all clients targeting one ComfyUI endpoint, including other processes."""

    def __init__(self, endpoint):
        self.endpoint = endpoint
        digest = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
        self.path = pathlib.Path(tempfile.gettempdir()) / f"npcforge-comfy-{digest}.lock"
        self.holder_path = self.path.with_suffix(".holder")      # who holds it, for the message of a wait that ran out
        self._threads = threading.RLock()
        self._owner = None
        self._depth = 0
        self._local = threading.local()

    def _note_holder(self):
        try:
            who = f"{threading.current_thread().name} in {pathlib.Path(sys.argv[0] or 'python').name}"
            self.holder_path.write_text(json.dumps({"pid": os.getpid(), "who": who, "since": time.strftime("%H:%M:%S")}), "utf-8")
        except OSError:
            pass

    def _forget_holder(self):
        try:
            self.holder_path.unlink()
        except OSError:
            pass

    def _busy_message(self):
        """'... (held by process 123, npc-worker in server.py, since 18:12:04)' when the holder left a note."""
        try:
            note = json.loads(self.holder_path.read_text("utf-8"))
            held = f" It is held by process {note['pid']} ({note['who']}) since {note['since']}."
        except (OSError, ValueError, KeyError, TypeError):
            held = ""
        return (f"Timed out waiting for ComfyUI at {self.endpoint} to become free: another job, another NPC Forge or another "
                f"program is still using it.{held}")

    def _open_and_lock(self, cancel, timeout=None):
        handle = self.path.open("a+b")
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return handle
                except OSError as exc:
                    busy = isinstance(exc, BlockingIOError) or exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK)
                    busy = busy or getattr(exc, "winerror", None) in (33, 36)
                    if not busy:
                        raise
                    if deadline is not None and time.monotonic() >= deadline:
                        raise LockBusy(self._busy_message()) from None
                    beat(cancel, "waiting for ComfyUI: another program is using it")
                    time.sleep(0.1)
        except BaseException:
            handle.close()
            raise

    @staticmethod
    def _unlock_and_close(handle):
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            handle.close()

    def acquire(self, cancel=None, timeout=None):
        # RLock.acquire() can block indefinitely. Poll it so a job cancelled while another local thread owns the
        # endpoint can leave promptly without ever calling ComfyUI's process-wide interrupt endpoint.
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        while True:
            if timeout == 0:
                acquired = self._threads.acquire(blocking=False)
            else:
                wait = 0.1 if deadline is None else max(0, min(0.1, deadline - time.monotonic()))
                acquired = self._threads.acquire(timeout=wait)
            if acquired:
                break
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if deadline is not None and time.monotonic() >= deadline:
                raise LockBusy(self._busy_message())
            beat(cancel, "waiting for ComfyUI: another job is using it")
        ident = threading.get_ident()
        outermost = self._owner != ident
        try:
            if outermost:
                remaining = None if deadline is None else max(0, deadline - time.monotonic())
                handle = self._open_and_lock(cancel, remaining)
                self._owner, self._depth = ident, 1
                self._local.handles = [handle]
                self._note_holder()
                beat(cancel, None)
            else:
                self._depth += 1
                self._local.handles.append(None)
        except BaseException:
            self._threads.release()
            raise
        return True

    def release(self):
        handles = getattr(self._local, "handles", None)
        if not handles:
            raise RuntimeError("Cannot release an unlocked ComfyUI operation lock")
        handle = handles.pop()
        self._depth -= 1
        try:
            if handle is not None:
                self._owner = None
                self._forget_holder()
                try:
                    self._unlock_and_close(handle)
                finally:
                    del self._local.handles
        finally:
            self._threads.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_value, tb):
        self.release()

    @contextmanager
    def hold(self, cancel=None, timeout=_DEFAULT_WAIT):
        """Hold the lock for a block. Waits LOCK_WAIT_SECONDS for another user at most (`timeout=None` waits for ever)."""
        self.acquire(cancel, LOCK_WAIT_SECONDS if timeout is _DEFAULT_WAIT else timeout)
        try:
            yield self
        finally:
            self.release()


_OPERATION_LOCKS = {}
_OPERATION_LOCKS_GUARD = threading.Lock()


def _endpoint_key(base):
    """Normalize host spelling and trailing slashes without conflating distinct reverse-proxy paths."""
    parsed = urllib.parse.urlsplit(base)
    if not parsed.hostname:
        return base.rstrip("/")
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port
    if port and not ((parsed.scheme.lower() == "http" and port == 80) or
                     (parsed.scheme.lower() == "https" and port == 443)):
        host += f":{port}"
    return urllib.parse.urlunsplit((parsed.scheme.lower(), host, parsed.path.rstrip("/"), "", ""))


def _operation_lock(endpoint):
    with _OPERATION_LOCKS_GUARD:
        return _OPERATION_LOCKS.setdefault(endpoint, _EndpointOperationLock(endpoint))


LISTEN_SECONDS = 0.3


def nobody_listens(url, seconds=LISTEN_SECONDS):
    """Whether `url` is on this PC and no program has its port open: known in `seconds`, where asking takes about two on Windows
    (it tries a closed port again and again before it says the connection was refused). A program that is only busy has its
    port open, since Windows itself takes the connection. False for another PC, which may just be slow to answer: ask it."""
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return False
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False
    try:
        with socket.create_connection((host, port), timeout=seconds):
            return False
    except OSError:
        return True


class Comfy:
    def __init__(self, base_url="http://127.0.0.1:8188", models=None):
        self.base = base_url.rstrip("/")
        self.client_id = "npc-generator-" + uuid.uuid4().hex
        self.models = {**DEFAULT_MODELS, **(models or {})}
        # ComfyUI's queue and interrupt endpoint are shared by every client. The endpoint lock serializes full runs
        # both within this process and across other NPC Forge processes pointed at the same ComfyUI server.
        self.operation_lock = _operation_lock(_endpoint_key(self.base))
        self._claiming = threading.local()       # the cancel flag of the run this thread is making, for the GPU hand-off in submit()

    # ---- low level -------------------------------------------------------
    def _request(self, method, path, data=None, headers=None, timeout=30):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            raise ComfyError(_format_http_error(method, path, e.code, body)) from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise ComfyUnreachable(f"Cannot reach ComfyUI at {self.base}: it did not answer in time.", busy=True, detail=str(e.reason)) from None
            raise ComfyUnreachable(f"Cannot reach ComfyUI at {self.base}. Is ComfyUI running?", detail=str(e.reason)) from None
        except TimeoutError:
            raise ComfyUnreachable(f"Timed out talking to ComfyUI ({method} {path})", busy=True) from None
        except (ConnectionError, http.client.HTTPException):
            # Was "ConnectionResetError: [WinError 10054] An existing connection was forcibly closed by the remote host"
            # (Trellis2 crashed ComfyUI on the RTX 5070 laptop, 2026-12-05).
            raise ComfyStopped(STOPPED) from None

    def get_json(self, path, timeout=30):
        return json.loads(self._request("GET", path, timeout=timeout))

    def closed(self):
        """Whether no program answers at ComfyUI's address on this PC, known without the two seconds a refused question takes."""
        return nobody_listens(self.base)

    # ---- status ----------------------------------------------------------
    def health(self, timeout=5):
        """Return {online, version, gpu, missing:[...]} without raising. `timeout` bounds the first probe, for a caller
        that must answer quickly while ComfyUI is busy; when it is not running at all, nobody_listens says so sooner."""
        if nobody_listens(self.base):
            return {"online": False, "error": f"Cannot reach ComfyUI at {self.base}. Is ComfyUI running?", "missing": []}
        try:
            stats = self.get_json("/system_stats", timeout=timeout)
        except ComfyError as e:
            return {"online": False, "error": str(e), "missing": []}
        missing = []
        for folder, key in (("diffusion_models", "unet"), ("text_encoders", "clip"), ("vae", "vae"),
                            ("loras", "edit_lora")):
            try:
                have = self.get_json(f"/models/{folder}", timeout=10)
            except ComfyError:
                have = []
            if self.models[key] not in have:
                missing.append(f"{folder}/{self.models[key]}")
        devices = stats.get("devices") or [{}]
        try:
            total = int(devices[0].get("vram_total") or 0) // 2 ** 20 if devices[0].get("type") != "cpu" else 0
        except (TypeError, ValueError):
            total = 0
        try:
            ram = int(stats.get("system", {}).get("ram_total") or 0) // 2 ** 20
        except (TypeError, ValueError):
            ram = 0
        return {
            "online": True,
            "version": stats.get("system", {}).get("comfyui_version"),
            "gpu": devices[0].get("name"),
            "vram_total_mb": total or None,                 # the card ComfyUI draws on (None: on the CPU, or not said)
            "ram_total_mb": ram or None,                    # the RAM of the PC ComfyUI runs on (npcgen/hardware.py RAM_SHARE)
            "missing": missing,
        }

    # ---- images ----------------------------------------------------------
    def upload_image(self, png_bytes, filename, image_type="temp", subfolder=None):
        """Upload into ComfyUI (default: its temp dir). Returns the LoadImage value."""
        subfolder = subfolder or f"npc_generator/{self.client_id}"
        boundary = "----npcgen" + uuid.uuid4().hex
        parts = []

        def field(name, value):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())

        field("type", image_type)
        field("subfolder", subfolder)
        field("overwrite", "true")
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{filename}"\r\n'
                      f'Content-Type: image/png\r\n\r\n').encode())
        parts.append(png_bytes)
        parts.append(f"\r\n--{boundary}--\r\n".encode())
        raw = self._request("POST", "/upload/image", data=b"".join(parts),
                            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=60)
        info = json.loads(raw)
        name = info["name"]
        if info.get("subfolder"):
            name = f'{info["subfolder"]}/{name}'
        return f"{name} [{image_type}]"

    def fetch_image(self, filename, subfolder="", image_type="temp"):
        return self.fetch_file(filename, subfolder, image_type)

    def fetch_file(self, filename, subfolder="", image_type="temp", byte_range=None):
        """Fetch an output file from ComfyUI (PNG, GLB, or another saved asset). `byte_range` = (first, last) asks for just
        that part of a big file; a server that ignores the request sends the whole file instead."""
        q = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": image_type})
        headers = {"Range": f"bytes={byte_range[0]}-{byte_range[1]}"} if byte_range else None
        return self._request("GET", "/view?" + q, headers=headers, timeout=60)

    def list_files(self, folder):
        """The names of the files in one of ComfyUI's own folders ("output", "input" or "temp"), newest first, in the form its
        nodes take (`name.glb [output]`). Needs a ComfyUI recent enough to have the listing; [] when it has not."""
        try:
            names = self.get_json(f"/internal/files/{folder}", timeout=15)
        except (ComfyError, ValueError):
            return []
        return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []

    # ---- running graphs --------------------------------------------------
    def prepare_picture(self, graph, cancel=None):
        from .gpu import GATE
        GATE.claim_picture(self, graph, cancel)

    def submit(self, graph):
        self.prepare_picture(graph, getattr(self._claiming, "cancel", None))
        body = json.dumps({"prompt": graph, "client_id": self.client_id}).encode()
        raw = self._request("POST", "/prompt", data=body, headers={"Content-Type": "application/json"})
        return json.loads(raw)["prompt_id"]

    def interrupt(self):
        try:
            self._request("POST", "/interrupt", data=b"{}", headers={"Content-Type": "application/json"}, timeout=10)
        except ComfyError:
            pass

    def free_memory(self):
        """Ask ComfyUI to unload every model and free memory (it does so as soon as it is idle)."""
        body = json.dumps({"unload_models": True, "free_memory": True}).encode()
        self._request("POST", "/free", data=body, headers={"Content-Type": "application/json"}, timeout=10)

    def _is_running(self, prompt_id):
        try:
            q = self.get_json("/queue", timeout=10)
        except ComfyError:
            return False
        return any(item[1] == prompt_id for item in q.get("queue_running", []))

    def _dequeue(self, prompt_id):
        try:
            body = json.dumps({"delete": [prompt_id]}).encode()
            self._request("POST", "/queue", data=body, headers={"Content-Type": "application/json"}, timeout=10)
        except ComfyError:
            pass

    def wait(self, prompt_id, cancel=None, timeout=900, poll=1.0):
        """Block until the prompt finishes; returns its history entry. A poll that gets no answer is tried again (BUSY_SILENCE_SECONDS, DOWN_SILENCE_SECONDS), and the job is told
        what is being waited for meanwhile; Cancel works throughout."""
        deadline = time.time() + timeout
        silent = None                                             # since when ComfyUI has not answered the polls, if it has not
        asked = None                                              # when it was last asked whether the prompt can still finish
        gone = 0                                                  # how many of those asks in a row found it nowhere
        while time.time() < deadline:
            if cancel is not None and cancel.is_set():
                if self._is_running(prompt_id):
                    self.interrupt()
                else:
                    self._dequeue(prompt_id)
                raise Cancelled()
            beat(cancel)
            try:
                hist = self.get_json(f"/history/{prompt_id}", timeout=15)
            except ComfyUnreachable as exc:
                silent = silent or time.time()
                if time.time() - silent > (BUSY_SILENCE_SECONDS if exc.busy else DOWN_SILENCE_SECONDS):
                    raise
                beat(cancel, "ComfyUI is busy and not answering: still waiting for its graph" if exc.busy else "ComfyUI is not answering: waiting for it")
                time.sleep(poll)
                continue
            silent = None
            entry = hist.get(prompt_id)
            if entry and entry.get("status", {}).get("completed") is not None:
                status = entry["status"]
                if status.get("status_str") != "success":
                    raise ComfyError(_format_exec_error(status))
                return entry
            if asked is None:
                asked = time.time()                               # (the first check comes LIVENESS_SECONDS after the first 'not yet')
            elif time.time() - asked >= LIVENESS_SECONDS:
                asked = time.time()
                state = self._prompt_state(prompt_id)
                gone = gone + 1 if state == "gone" else 0
                if state == "crashed":
                    raise ComfyError(WORKER_DIED)
                if gone >= 2:                                     # twice, so a prompt that finished between two requests is not blamed
                    raise ComfyError(DROPPED)
            time.sleep(poll)
        raise ComfyError(f"ComfyUI job {prompt_id} did not finish within {timeout}s")

    def _prompt_state(self, prompt_id):
        """Whether a prompt that has not finished can still finish: "queued" (waiting or running in a live worker), "gone" (in
        neither list), "crashed" (listed, but ComfyUI's log says its prompt worker died), or None when ComfyUI cannot say."""
        try:
            q = self.get_json("/queue", timeout=10)
        except ComfyError:
            return None
        listed = any(isinstance(item, (list, tuple)) and len(item) > 1 and item[1] == prompt_id
                     for key in ("queue_running", "queue_pending") for item in (q.get(key) or []))
        if not listed:
            return "gone"
        return "crashed" if self._worker_died() else "queued"

    def _worker_died(self):
        """Whether ComfyUI's log (/internal/logs/raw, ComfyUI 0.3 and later) shows its prompt worker thread ending in an
        exception: Python prints "Exception in thread ... (prompt_worker):", and ComfyUI never starts it again. A ComfyUI that
        has no such endpoint is not asked again."""
        if getattr(self, "_no_log", False):
            return False
        try:
            log = self.get_json("/internal/logs/raw", timeout=10)
        except ComfyError:
            self._no_log = True
            return False
        entries = log.get("entries") if isinstance(log, dict) else None
        if not isinstance(entries, list):
            return False
        text = "".join(str(e.get("m", "")) for e in entries if isinstance(e, dict))
        return "Exception in thread" in text and "(prompt_worker)" in text

    def run_entry(self, graph, cancel=None, timeout=900, unload_models=False):
        """Submit a graph and return its ComfyUI history entry after it finishes.

        `unload_models` frees VRAM before and after a memory-heavy graph, while keeping the endpoint lock for the whole run.
        """
        with self.operation_lock.hold(cancel):
            self._claiming.cancel = cancel
            if unload_models:
                self.prepare_picture(graph, cancel)
                try:
                    self.free_memory()
                except ComfyError:
                    pass
            try:
                return self.wait(self.submit(graph), cancel=cancel, timeout=timeout)
            finally:
                self._claiming.cancel = None
                if unload_models:
                    from . import gpu
                    try:
                        self.free_memory()
                    except ComfyError:
                        pass
                    else:
                        gpu.release_comfy(self)

    def run(self, graph, cancel=None, timeout=900):
        """Submit a graph, wait, and return the first output image as PNG bytes."""
        with self.operation_lock.hold(cancel):
            self._claiming.cancel = cancel
            try:
                entry = self.wait(self.submit(graph), cancel=cancel, timeout=timeout)
            finally:
                self._claiming.cancel = None
            for node_out in entry.get("outputs", {}).values():
                for img in node_out.get("images", []):
                    return self.fetch_image(img["filename"], img.get("subfolder", ""), img.get("type", "temp"))
            raise ComfyError("ComfyUI finished but produced no image")


def _format_http_error(method, path, code, body):
    try:
        data = json.loads(body)
    except ValueError:
        return f"{method} {path} -> HTTP {code}: {body[:500]}"
    msg = (data.get("error") or {}).get("message") or str(data.get("error"))
    details = []
    for node_id, err in (data.get("node_errors") or {}).items():
        for e in err.get("errors", []):
            details.append(f'node {node_id} ({err.get("class_type")}): {e.get("message")} {e.get("details", "")}'.strip())
    return f"ComfyUI rejected the workflow: {msg}" + ("".join("\n  - " + d for d in details))


def _format_exec_error(status):
    for kind, payload in status.get("messages", []):
        if kind == "execution_error":
            return (f'ComfyUI failed in node {payload.get("node_id")} ({payload.get("node_type")}): '
                    f'{payload.get("exception_message", "").strip()}')
    return "ComfyUI reported a failed run"


# ---- graph builders -------------------------------------------------------------------------------
def _moss_loaders(models):
    """The three loader nodes both MOSS-Image graphs start with (node ids 1-3)."""
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": models["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": models["clip"], "type": "moss_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": models["vae"]}},
    }


def _moss_slg(model):
    """Skip-layer guidance on the negative branch, the one extra both MOSS-Image templates ship."""
    return {"class_type": "SkipLayerGuidanceDiTSimple", "inputs": {
        "model": model, "double_layers": "", "single_layers": MOSS_SLG_LAYERS, "start_percent": 0.0, "end_percent": 1.0}}


def t2i_graph(models, prompt, negative, width, height, seed, steps=MOSS_STEPS, cfg=MOSS_CFG):
    """Text-to-image, mirroring the user's image_moss_image_t2i workflow (MOSS-Image SFT, no edit LoRA).

    `negative` is the model's recommended line ("nsfw, worst quality, bad anatomy, watermark, jpeg artifact"). MOSS-Image
    runs at a real cfg, so unlike the cfg-1 engines it does use the negative branch.
    """
    g = _moss_loaders(models)
    g["4"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}}
    g["5"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative}}
    g["6"] = {"class_type": "EmptyFlux2LatentImage", "inputs": {
        "width": int(width), "height": int(height), "batch_size": 1}}
    g["8"] = _moss_slg(["1", 0])
    g["9"] = {"class_type": "KSampler", "inputs": {
        "model": ["8", 0], "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0],
        "seed": int(seed), "steps": int(steps), "cfg": float(cfg),
        "sampler_name": "er_sde", "scheduler": "simple", "denoise": 1}}
    g["10"] = {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["3", 0]}}
    g["11"] = {"class_type": "PreviewImage", "inputs": {"images": ["10", 0]}}
    return g


_LATENT_NODES = ("EmptyFlux2LatentImage", "EmptySD3LatentImage", "EmptyLatentImage", "EmptyHiDreamO1LatentImage")


def graph_size(graph):
    """(width, height) a text-to-image or edit graph will draw at: the literal size when it is baked in, else None when the
    graph follows a reference's shape (only ComfyUI knows that). The latent node is found by its class, so a caller can ask
    whichever builder made the graph rather than assume its node ids."""
    latent = next((n for n in graph.values() if n.get("class_type") in _LATENT_NODES), None)
    if latent is None:
        return None
    width, height = latent["inputs"]["width"], latent["inputs"]["height"]
    if isinstance(width, list) or isinstance(height, list):
        return None
    return int(width), int(height)


def graph_seed(graph):
    """The seed the graph will draw with, whichever of the builders made it: a KSampler's own seed, or the noise node a
    custom sampler (Ming's SamplerCustomAdvanced) draws from."""
    for node in graph.values():
        if node.get("class_type") == "KSampler":
            return node["inputs"]["seed"]
    for node in graph.values():
        if node.get("class_type") == "RandomNoise":
            return node["inputs"]["noise_seed"]
    return None


def graph_prompt(graph):
    """The positive prompt text the graph encodes, whichever of the builders made it (the negative is the other encoder,
    which an edit graph has two of)."""
    for node in graph.values():
        kind = node.get("class_type")
        if kind in ("CLIPTextEncode", "TextEncodeMOSSImageEdit", "TextEncodeMingImageEdit"):
            text = node["inputs"].get("prompt") or node["inputs"].get("text")
            if text:
                return text
    return None


def edit_graph(models, image, prompt, seed, steps=MOSS_EDIT_STEPS, cfg=MOSS_EDIT_CFG, megapixels=1.0, size=None, negative=""):
    """Instruction edit of one or more reference images, mirroring the image_moss_image_edit workflow.

    `image` is a ComfyUI image name, or a list of them (the edit LoRA takes up to four; 1-3 work best). Each reference is
    scaled to the output size and encoded into the prompt node as reference latents, so pass references that already share
    the output's aspect ratio. size=None keeps the first (rescaled) reference's size; size=(w, h) forces it.
    """
    refs = [image] if isinstance(image, str) else list(image)
    g = _moss_loaders(models)
    g["4"] = {"class_type": "LoraLoaderModelOnly", "inputs": {
        "model": ["1", 0], "lora_name": models["edit_lora"], "strength_model": 1.0}}
    encoder_inputs = {}
    for j, name in enumerate(refs):
        load_id, scale_id = str(20 + 2 * j), str(21 + 2 * j)
        g[load_id] = {"class_type": "LoadImage", "inputs": {"image": name}}
        g[scale_id] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
            "image": [load_id, 0], "upscale_method": "lanczos", "megapixels": float(megapixels), "resolution_steps": 16}}
        encoder_inputs[f"images.image_{j}"] = [scale_id, 0]
    if size is None:
        g["10"] = {"class_type": "GetImageSize", "inputs": {"image": ["21", 0]}}
        width, height = ["10", 0], ["10", 1]
    else:
        width, height = int(size[0]), int(size[1])
    g["11"] = {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
    g["12"] = {"class_type": "TextEncodeMOSSImageEdit", "inputs": {
        "clip": ["2", 0], "vae": ["3", 0], "prompt": prompt, "edit_format": MOSS_EDIT_FORMAT, "image_strength": 1.0,
        **encoder_inputs}}
    g["13"] = {"class_type": "TextEncodeMOSSImageEdit", "inputs": {
        "clip": ["2", 0], "vae": ["3", 0], "prompt": negative, "edit_format": MOSS_EDIT_FORMAT, "image_strength": 1.0,
        **encoder_inputs}}
    g["14"] = _moss_slg(["4", 0])
    g["15"] = {"class_type": "KSampler", "inputs": {
        "model": ["14", 0], "positive": ["12", 0], "negative": ["13", 0], "latent_image": ["11", 0],
        "seed": int(seed), "steps": int(steps), "cfg": float(cfg),
        "sampler_name": "euler", "scheduler": "normal", "denoise": 1}}
    g["16"] = {"class_type": "VAEDecode", "inputs": {"samples": ["15", 0], "vae": ["3", 0]}}
    g["17"] = {"class_type": "PreviewImage", "inputs": {"images": ["16", 0]}}
    return g


# ---- SenseNova U1.6 and Ming Image 0.2 Design ---------------------------------------------------------------------
# Both are transcribed from the ComfyUI templates "SenseNova U1.6: Text to Image / Image Edit" and "Ming Image 0.2 Design:
# Text to Image / Image Edit", with the prompt enhancer left out: the wording NPC Forge builds goes to the model as written
# (the enhancer would rewrite it, and its own text encoder is another 16-18 GB on the card).
SENSENOVA_CHECKPOINT = "sensenova_u1.6_8b_mot_int8_convrot.safetensors"
SENSENOVA_LORA = "sensenova_u1.6_8b_mot_8step_lora_bf16.safetensors"
SENSENOVA_PASSES = 5          # the self-correction loop: it draws, reads its own picture and corrects, up to this many times
SENSENOVA_STEPS = 8           # ... one 8-step pass each (the 8-step LoRA), so about 40 steps in all rather than 250
SENSENOVA_CFG = 1.0
MING_UNET = "ming_image_0.2_design_int8_convrot.safetensors"
MING_CLIP = "ming_image_0.2_ling_mini_2.0_int8_convrot.safetensors"
MING_VAE = "ming_image_vae_bf16.safetensors"
MING_STEPS = 12
MING_MAX_SHIFT, MING_BASE_SHIFT = 1.15, 0.5
MING_SHIFT_SIZE = 1536        # the canvas the template computes the Flux shift at when the size follows a reference


def _refs_size(g, size, megapixels, first_ref):
    """(width, height) for the empty latent: the size asked for, or the first reference scaled to `megapixels` (as a link,
    since only ComfyUI knows that size). The node ids are the builders', so a caller can ask rather than assume them."""
    if size is not None:
        return int(size[0]), int(size[1])
    g["90"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
        "image": first_ref, "upscale_method": "lanczos", "megapixels": float(megapixels), "resolution_steps": 16}}
    g["91"] = {"class_type": "GetImageSize", "inputs": {"image": ["90", 0]}}
    return ["91", 0], ["91", 1]


def _scaled_refs(g, refs, size, megapixels):
    """Load every reference and scale them all onto one canvas, returning (width, height) for the latent and the autogrow
    inputs for the encoder. The big models encode the references at the canvas the latent uses (Ming resizes them to the
    first one, SenseNova's template measures the resized reference), so they are scaled here rather than left at whatever
    size they came in.

    The keys are the API's flat dotted form (`images.image_1`), not a nested dict: ComfyUI matches an autogrow input by
    that exact key, and a nested `images` dict is dropped without a word (the node is handed an empty dict), so the
    picture would be drawn from the prompt alone. Qwen 2.1's builder uses the same form.
    """
    images, loads = {}, []
    for j, name in enumerate(refs):
        load_id = str(20 + 2 * j)
        g[load_id] = {"class_type": "LoadImage", "inputs": {"image": name}}
        loads.append(load_id)
    width, height = _refs_size(g, size, megapixels, [loads[0], 0])
    for j, load_id in enumerate(loads):
        scale_id = str(21 + 2 * j)
        g[scale_id] = {"class_type": "ImageScale", "inputs": {
            "image": [load_id, 0], "upscale_method": "lanczos", "width": width, "height": height, "crop": "disabled"}}
        images[f"images.image_{j + 1}"] = [scale_id, 0]
    return width, height, images


def _sensenova_self_correction(g, positive, negative, latent, seed, steps, cfg):
    """The loop both SenseNova graphs draw in (node ids 10-19): the model is asked to look at the picture it has made and
    correct it, and stops as soon as it asks for no further image (EndLoop's termination), or after SENSENOVA_PASSES.

    The carried value is [positive, negative, the picture so far]; the first pass has no picture yet, so the switch hands the
    conditioning node nothing (its `samples` is optional) rather than the empty latent."""
    g["10"] = {"class_type": "CreateList", "inputs": {
        "inputs.input0": positive, "inputs.input1": negative, "inputs.input2": latent}}
    g["11"] = {"class_type": "StartLoop", "inputs": {
        "mode": "simple", "mode.num_iterations": SENSENOVA_PASSES, "cache_iterations": False,
        "initial_iteration_value": ["10", 0]}}
    g["12"] = {"class_type": "GetItemFromList", "inputs": {"list": ["11", 4], "index": 0}}
    g["13"] = {"class_type": "GetItemFromList", "inputs": {"list": ["11", 4], "index": 1}}
    g["14"] = {"class_type": "GetItemFromList", "inputs": {"list": ["11", 4], "index": 2}}
    g["15"] = {"class_type": "ComfySwitchNode", "inputs": {"on_false": ["14", 0], "switch": ["11", 1]}}
    g["16"] = {"class_type": "SenseNovaConditioning", "inputs": {
        "clip": ["1", 1], "conditioning": ["12", 0], "negative": ["13", 0], "task": "self-correction",
        "task.samples": ["15", 0], "max_tokens": 1024}}
    g["17"] = {"class_type": "KSampler", "inputs": {
        "model": ["2", 0], "positive": ["16", 0], "negative": ["16", 2], "latent_image": ["14", 0],
        "seed": int(seed), "steps": int(steps), "cfg": float(cfg),
        "sampler_name": "euler", "scheduler": "simple", "denoise": 1}}
    g["18"] = {"class_type": "CreateList", "inputs": {
        "inputs.input0": ["16", 0], "inputs.input1": ["16", 2], "inputs.input2": ["17", 0]}}
    g["19"] = {"class_type": "EndLoop", "inputs": {
        "output_value": ["18", 0], "next_iteration_value": ["18", 0], "accumulate": False, "termination0": ["16", 1]}}
    return g


def _sensenova_loaders():
    """The checkpoint both SenseNova graphs start with (node ids 1-2): one file holds the model, the text encoder and the VAE,
    and the 8-step LoRA is what makes a pass cost 8 steps instead of 50."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": SENSENOVA_CHECKPOINT}},
        "2": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["1", 0], "lora_name": SENSENOVA_LORA, "strength_model": 1.0}},
    }


def sensenova_t2i(prompt, width, height, seed, steps=SENSENOVA_STEPS):
    """Text to image with SenseNova U1.6, mirroring the user's image_sensenova_u16_t2i workflow (self-correction on, the
    8-step LoRA, no prompt enhancer). There is no negative prompt: a pass runs at cfg 1, where the negative branch has no
    effect, so the loop carries an empty one only to keep the conditioning pair complete."""
    g = _sensenova_loaders()
    g["3"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": prompt}}
    g["4"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": ""}}
    g["5"] = {"class_type": "EmptyHiDreamO1LatentImage", "inputs": {
        "width": int(width), "height": int(height), "batch_size": 1}}
    _sensenova_self_correction(g, ["3", 0], ["4", 0], ["5", 0], seed, steps, SENSENOVA_CFG)
    g["40"] = {"class_type": "GetItemFromList", "inputs": {"list": ["19", 0], "index": 0}}
    g["41"] = {"class_type": "GetItemFromList", "inputs": {"list": ["19", 0], "index": 2}}
    g["42"] = {"class_type": "SenseNovaInterleaveDecode", "inputs": {
        "clip": ["1", 1], "conditioning": ["40", 0], "samples": ["41", 0]}}
    g["43"] = {"class_type": "PreviewImage", "inputs": {"images": ["42", 1]}}
    return g


def sensenova_edit(refs, prompt, negative, seed, steps=SENSENOVA_STEPS, size=None, megapixels=1.0):
    """Instruction edit of one or more reference images with SenseNova U1.6, mirroring image_sensenova_u16_image_edit
    (HiDream-O1 Reference Images, then the same self-correction loop). `size` forces the canvas; size=None keeps the first
    reference's shape at `megapixels`, as the other big engines do."""
    refs = [refs] if isinstance(refs, str) else list(refs)
    g = _sensenova_loaders()
    g["3"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": prompt}}
    g["4"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": negative}}
    width, height, images = _scaled_refs(g, refs, size, megapixels)
    g["6"] = {"class_type": "HiDreamO1ReferenceImages", "inputs": {
        "positive": ["3", 0], "negative": ["4", 0], **images}}
    g["7"] = {"class_type": "EmptyHiDreamO1LatentImage", "inputs": {
        "width": width, "height": height, "batch_size": 1}}
    _sensenova_self_correction(g, ["6", 0], ["6", 1], ["7", 0], seed, steps, SENSENOVA_CFG)
    g["40"] = {"class_type": "GetItemFromList", "inputs": {"list": ["19", 0], "index": 0}}
    g["41"] = {"class_type": "GetItemFromList", "inputs": {"list": ["19", 0], "index": 2}}
    g["42"] = {"class_type": "SenseNovaInterleaveDecode", "inputs": {
        "clip": ["1", 1], "conditioning": ["40", 0], "samples": ["41", 0]}}
    g["43"] = {"class_type": "PreviewImage", "inputs": {"images": ["42", 1]}}
    return g


def _ming_loaders():
    """The three files both Ming graphs start with (node ids 1-3)."""
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": MING_UNET, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": MING_CLIP, "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": MING_VAE}},
    }


def _ming_sampler(g, model, conditioning, latent, seed, steps, width, height):
    """The sampling half both Ming graphs share (node ids 4-15): the template's Flux shift, the kitchen attention backend,
    then Euler with the LCM sampler and a simple 12-step schedule. Ming is drawn at cfg 1 with no negative branch at all
    (BasicGuider takes the positive conditioning only), so an edit's negative wording never reaches the model."""
    g["4"] = {"class_type": "ModelSamplingFlux", "inputs": {
        "model": model, "max_shift": MING_MAX_SHIFT, "base_shift": MING_BASE_SHIFT,
        "width": int(width), "height": int(height)}}
    g["5"] = {"class_type": "ModelAttentionBackend", "inputs": {"model": ["4", 0], "attention": "comfy kitchen attention"}}
    g["8"] = {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}}
    g["9"] = {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}}
    g["10"] = {"class_type": "BasicScheduler", "inputs": {
        "model": ["5", 0], "scheduler": "simple", "steps": int(steps), "denoise": 1}}
    g["11"] = {"class_type": "BasicGuider", "inputs": {"model": ["5", 0], "conditioning": conditioning}}
    g["12"] = {"class_type": "SamplerLCM", "inputs": {"s_noise": 1.02, "s_noise_end": 1.0, "noise_clip_std": 0.0}}
    g["13"] = {"class_type": "SamplerCustomAdvanced", "inputs": {
        "noise": ["8", 0], "guider": ["11", 0], "sampler": ["12", 0], "sigmas": ["10", 0], "latent_image": latent}}
    g["14"] = {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["3", 0]}}
    g["15"] = {"class_type": "PreviewImage", "inputs": {"images": ["14", 0]}}
    return g


def ming_t2i(prompt, width, height, seed, steps=MING_STEPS):
    """Text to image with Ming Image 0.2 Design, mirroring the user's image_ming_image_01_design_t2i workflow (no prompt
    enhancer). There is no negative branch: the template draws at cfg 1 with the positive conditioning only."""
    g = _ming_loaders()
    g["6"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}}
    g["7"] = {"class_type": "EmptyLatentImage", "inputs": {
        "width": int(width), "height": int(height), "batch_size": 1}}
    return _ming_sampler(g, ["1", 0], ["6", 0], ["7", 0], seed, steps, width, height)


def ming_edit(refs, prompt, negative, seed, steps=MING_STEPS, size=None, megapixels=1.0):
    """Instruction edit of one to eight reference images with Ming Image 0.2 Design, mirroring
    image_ming_image_01_design_image_edit. TextEncodeMingImageEdit resizes every reference after the first to the first one's
    canvas and the latent has to match it, so the references are scaled to the canvas the latent uses."""
    refs = [refs] if isinstance(refs, str) else list(refs)
    g = _ming_loaders()
    width, height, images = _scaled_refs(g, refs, size, megapixels)
    g["6"] = {"class_type": "TextEncodeMingImageEdit", "inputs": {
        "clip": ["2", 0], "vae": ["3", 0], "prompt": prompt, **images}}
    g["7"] = {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
    return _ming_sampler(g, ["1", 0], ["6", 0], ["7", 0], seed, steps,
                         width if isinstance(width, int) else MING_SHIFT_SIZE, height if isinstance(height, int) else MING_SHIFT_SIZE)
