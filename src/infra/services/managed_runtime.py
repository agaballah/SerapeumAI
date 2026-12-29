"""Application-owned, pinned offline CPU and qualified Vulkan runtime.

Supports exact legacy trial and selected coordinator kit profiles; neither
is an independent engineering authority or automatically downloaded.
No discovery/download, external provider, user account or system mutation. The
installer marker makes missing or altered assets fail closed to local review.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
import tempfile
import threading
import re
import logging
from contextlib import contextmanager

RUNTIME_ZIP_SHA="60d3182c9ef369847771545e47a28904823e3309ca5c36044f1ab503c00acf9f"
MODEL_NAME="qwen2.5-1.5b-instruct-q4_k_m.gguf"
MODEL_SHA="6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
SELECTED_MODEL_NAME="Qwen3.5-9B-Q4_K_M.gguf"
SELECTED_MODEL_SHA="cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13"
SELECTED_MODEL_LICENSE_SHA="bbedc3fda3305820b977265f01b8619d87570a6739de3a5582c3464840f1e57a"
SELECTED_QUANT_NOTICE_SHA="96c83488a77028fe35234a401cb6166102701e3ae4593d692e7ec5f53eb5a6a9"
ALIAS="serapeum-managed-offline-candidate"
MARKER="managed-runtime.required"
RUNTIME_DIR="managed_runtime"
LICENSE_PINS={
    "llama-LICENSE":"94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d",
    "qwen-LICENSE":"832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e",
}
# Exact members from verified llama.cpp b13494 Windows CPU archive.
RUNTIME_PINS={
    "LICENSE-LLVM-OpenMP":"fdad1758a9e1f9d5a81e18879b3406772115edc92c24bfa36b70c654f325e8e4",
    "ggml-base.dll":"6101e831e01acdc7a85f28fde632290602d1c682fb7b9d407ffc4f32bdd2fefd",
    "ggml-cpu-alderlake.dll":"ea07624779eafc5d992b3cc09cc55ce64f545b8b36af862c5be148684e967ace",
    "ggml-cpu-cannonlake.dll":"c7210c4d162285d7f1bfb2612f21849ee8136ad286afa8404ad2c3f14c640374",
    "ggml-cpu-cascadelake.dll":"5269f1b1661702ccc246b722e2d9849b4991fd10191cae40be34ff800c7e2d68",
    "ggml-cpu-cooperlake.dll":"9029c3921f67287d2b191f2ca3fc06f62056b527dae663d6aaa96e960305a1b5",
    "ggml-cpu-haswell.dll":"9eb4433412f66d6afc4ccbac7be02b18c9d5b1fc103a69019110511fe500e3a7",
    "ggml-cpu-icelake.dll":"4aeeee34caaaa208a57d1235660c37714941cdc1a2c15b122560f5a23a0c85db",
    "ggml-cpu-ivybridge.dll":"aa1bbff9f98ac0ba2b78066c4a109922536531511ce1386464ca313b8f402b55",
    "ggml-cpu-piledriver.dll":"8eec469039929741d42be562de04430c07f727b28345390950a847b1f3168420",
    "ggml-cpu-sandybridge.dll":"f416fa3d0f99b2948e1fe0d0aeb4b94746f69900994c69e04774252786ac0204",
    "ggml-cpu-sapphirerapids.dll":"a2a0c23a55a7fa34d14f01e1507d055f506744cd5dfb92e230f9af8275fa76c1",
    "ggml-cpu-skylakex.dll":"9606e42ed76d5cf470932bcf6d8a8b857046068be746829e8234cecefb3e2346",
    "ggml-cpu-sse42.dll":"f517ce22bce69011f44182133aa00237ca3e9812c8e6700a2a2c6628ddeac2fe",
    "ggml-cpu-x64.dll":"3559483e736a19e1b5ace6920041ac24f8a442c89e2239133c9e5d545925bf7a",
    "ggml-cpu-zen4.dll":"32387a9d13c3be363238145b73803024e399227da151daaeb519b36c3adc998e",
    "ggml.dll":"4c5c05f5a6182753fa0758b89b9396cc89877aa7fc5f1cce2322b67ecb91310c",
    "libomp.dll":"1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40",
    "llama-common.dll":"021c80605d734d359ed1f75b221a4bab62f4ecb0747b7634cd11a60da5a104e1",
    "llama-server-impl.dll":"97ad01b2e2a49758edaa405e858d03426d8b3003c11682bb132408018be71b5e",
    "llama-server.exe":"b714cd757417b45d1a1f000fdf5846e8a6db426705e8de958c96209d78ceb743",
    "llama.dll":"7b9f17d1c4c14f1266b5118bf4f3413c65adff461ffa375599fb2a405dd55bc3",
    "mtmd.dll":"0fbdc041237ae070987f9b39a9ca67308f2c040bb058d1116f9414ef0e190314",
}

# Exact EV566 same-model qualified Vulkan archive and source notices.
VULKAN_ZIP_SHA="8f818781ad7e71cd4456761a57a8dde9b070dc4ec925d8aa76fc5ba84985452f"
VULKAN_BACKEND_PINS={"ggml-vulkan.dll":"aee130429c3d97855142bd8b7ac48736b97bacd12a282340a0cb550e4194439a"}
VULKAN_NOTICE_PINS={'shaderc-LICENSE': 'c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4', 'glslang-LICENSE': '17e70c676e1521ff3e4686f04a2053d93a7e28a33be8de7ec37ab0ff72feb677', 'spirv-tools-LICENSE': 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30', 'spirv-headers-LICENSE': 'ea43b1de38a6f90c488800d66dec1ed671e68cda530266bc96951fb5b6307613', 'vulkan-headers-LICENSE': '95ad366d23fadf701d355bc45fb8b82ae2d700239471d35d41286ac3b08ff903', 'vulkan-headers-Apache-2.0': 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30', 'vulkan-headers-MIT': '1ca3502222d967f3be5751c55f6b7ee735b5383909c3b501495f54b216dbf227'}
VULKAN_PINS={**VULKAN_BACKEND_PINS,**VULKAN_NOTICE_PINS}
VULKAN_START_RAM_MIB=6144
VULKAN_START_VRAM_MIB=6800
VULKAN_STOP_RAM_MIB=2560
VULKAN_STOP_VRAM_MIB=768


def _sha(path):
    h=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""):h.update(block)
    return h.hexdigest()


def _verify_file(root,relative,digest):
    path=root/relative
    if path.is_symlink() or not path.is_file() or path.resolve().parent!=root.resolve():
        raise ValueError(f"Offline asset missing or unsafe: {relative}")
    if _sha(path)!=digest:
        raise ValueError(f"Offline asset failed integrity check: {relative}")
    return path


def model_profile(name):
    """Only exact app-owned kit profiles; no project-controlled model paths."""
    if name==MODEL_NAME:
        return {"name":MODEL_NAME,"sha":MODEL_SHA,"notices":dict(LICENSE_PINS),
                "context":3072,"min_available_gib":3,"extra_args":[]}
    if name==SELECTED_MODEL_NAME:
        return {"name":SELECTED_MODEL_NAME,"sha":SELECTED_MODEL_SHA,
                "notices":{"llama-LICENSE":LICENSE_PINS["llama-LICENSE"],"qwen-LICENSE":SELECTED_MODEL_LICENSE_SHA,
                           "quantization-README.md":SELECTED_QUANT_NOTICE_SHA},
                # 9.04 GiB runtime peak on hosted CPU at 8192 context;
                # 11 GiB available startup floor is conservative, not a
                # physical laptop or continuous whole-process guarantee.
                "context":8192,"min_available_gib":11,"extra_args":["--reasoning","off"]}
    raise ValueError("Unrecognized app-owned offline model.")


def _payload_shape(root):
    """Cheap structural standby check; full SHA verification remains at launch."""
    root=Path(root)
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Verified local runtime payload is missing.")
    names={p.name for p in root.iterdir()}
    models=names & {MODEL_NAME,SELECTED_MODEL_NAME}
    if len(models)!=1:
        raise ValueError("Offline runtime files are missing or unexpected. Use the exact offline kit.")
    profile=model_profile(models.pop())
    pins={**RUNTIME_PINS,**profile["notices"],profile["name"]:profile["sha"]}
    if "ggml-vulkan.dll" in names and profile["name"]==SELECTED_MODEL_NAME:
        pins.update(VULKAN_PINS)
    if names!=set(pins):
        raise ValueError("Offline runtime files are missing or unexpected. Use the exact offline kit.")
    for name in pins:
        p=root/name
        if p.is_symlink() or not p.is_file() or p.resolve().parent!=root.resolve():
            raise ValueError(f"Offline asset missing or unsafe: {name}")
    return root,profile,pins


def verify_payload(root):
    """Verify one exact pinned runtime, model and notices before any child."""
    root,profile,pins=_payload_shape(root)
    for name,digest in pins.items():_verify_file(root,name,digest)
    return root/"llama-server.exe",root/profile["name"]


def require_memory_headroom(profile):
    import psutil
    minimum=profile["min_available_gib"]
    available=psutil.virtual_memory().available/(1024**3)
    if available<minimum:
        raise ValueError(f"Not enough available RAM for the local assistant ({available:.1f} GiB available; {minimum} GiB startup minimum). Local document review is available. Close other applications and restart SerapeumAI to retry.")

def vulkan_gpu_snapshot():
    """Read the installed driver utility, not a bundled proprietary component.
    Only the single RTX 4060 laptop GPU profile actually exercised by EV566 is
    admitted. Unknown adapters, unavailable telemetry or parsing fail closed.
    """
    import psutil
    utility=Path(os.environ.get("SystemRoot", r"C:\Windows"))/"System32"/"nvidia-smi.exe"
    result=subprocess.run([str(utility),"--query-gpu=name,memory.total,memory.free",
        "--format=csv,noheader,nounits"],capture_output=True,text=True,timeout=5,
        check=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    rows=[line.split(",") for line in result.stdout.splitlines() if line.strip()]
    if len(rows)!=1 or len(rows[0])!=3:raise ValueError("Unqualified GPU profile.")
    name,total,free=(x.strip() for x in rows[0])
    if not re.fullmatch(r"NVIDIA GeForce RTX 4060(?: Laptop GPU)?",name,re.I) or not 7800<=int(total)<=8192:
        raise ValueError("Unqualified GPU profile.")
    return psutil.virtual_memory().available//2**20,int(free)


def select_runtime_backend(root,profile):
    """No download, different model or unsupported GPU guess.
    CPU remains the independent original safe path at its unchanged RAM floor.
    """
    if profile["name"]==SELECTED_MODEL_NAME and (root/"ggml-vulkan.dll").is_file():
        try:
            ram,vram=vulkan_gpu_snapshot()
            if ram>=VULKAN_START_RAM_MIB and vram>=VULKAN_START_VRAM_MIB:return "vulkan"
        except (OSError,ValueError,subprocess.SubprocessError):
            pass
    require_memory_headroom(profile)
    return "cpu"

def runtime_launch_options(root,profile,backend):
    """Exact tested invocation; one slot for GPU, original CPU profile unchanged."""
    if backend=="vulkan":
        if profile["name"]!=SELECTED_MODEL_NAME:raise ValueError("Unqualified Vulkan model profile.")
        return ["--device","Vulkan0","-ngl","auto","--fit","on","--fit-target","1024",
                "--fit-ctx","8192","-c","8192","-np","1","-t","4","--reasoning","off",
                "--load-mode","dio","-lv","4"]
    if backend!="cpu":raise ValueError("Unqualified local runtime backend.")
    options=["-ngl","0","-c",str(profile["context"]),"-t","4",*profile["extra_args"]]
    return ["--device","none",*options] if (root/"ggml-vulkan.dll").exists() else options


def qualified_vulkan_startup(log):
    return bool(re.search(r"offloaded 33/33 layers",log,re.I)
                and re.search(r"n_ctx\s*=\s*8192\b",log)
                and re.search(r"using device Vulkan0 \(NVIDIA GeForce RTX 4060(?: Laptop GPU)?\)",log,re.I)
                and re.search(r"load_mode\s*=\s*dio",log,re.I)
                and re.search(r"n_slots\s*=\s*1,\s*n_ctx_slot\s*=\s*8192",log,re.I)
                and not re.search(r"falling back to buffered I/O",log,re.I))


class ManagedRuntime:
    def __init__(self,install_root):
        self.root=Path(install_root).resolve()
        self.process=None
        self.url=None
        self.token=None
        self.reason="Offline runtime not started."
        self.ready=False
        self.context_tokens=3072
        self._private_temp=None
        self._restart_permitted=True
        self._guard_failed=False
        self._guard_stop=None
        self._guard_thread=None
        self._runtime_log=bytearray()
        self._capture_startup=False
        self._log_thread=None
        self.backend="unselected"

    def _drain_vulkan_startup(self,proc):
        # Keep only bounded startup metadata in memory. Inference logging is
        # discarded; no prompts, project texts, tokens or logs on disk.
        try:
            while True:
                chunk=proc.stdout.read1(4096)
                if not chunk:return
                if self._capture_startup and len(self._runtime_log)<131072:
                    self._runtime_log.extend(chunk[:131072-len(self._runtime_log)])
        except (OSError,ValueError):pass

    def _guard_vulkan(self,proc):
        while not self._guard_stop.wait(.6):
            if proc.poll() is not None:return
            try:
                ram,vram=vulkan_gpu_snapshot()
                if ram>=VULKAN_STOP_RAM_MIB and vram>=VULKAN_STOP_VRAM_MIB:continue
                reason="Local Vulkan runtime resource safety threshold breached."
            except (OSError,ValueError,subprocess.SubprocessError):
                reason="Local Vulkan runtime resource monitoring unavailable."
            self._guard_failed=True; self._restart_permitted=False; self.ready=False; self.reason=reason
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
            except OSError:pass
            return

    def start(self,timeout=120):
        self._restart_permitted=False
        self._guard_failed=False
        from src.infra.services.local_http import local_get
        try:
            exe,model=verify_payload(self.root/RUNTIME_DIR)
            if os.name!="nt":
                raise ValueError("The pinned CPU payload is Windows-only.")
            profile=model_profile(model.name)
            self.backend=select_runtime_backend(exe.parent,profile)
            self.context_tokens=profile["context"]
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            self.url=f"http://127.0.0.1:{port}"
            self.token=secrets.token_urlsafe(32)
            # Private process environment: no inherited credentials,
            # runtime options or user caches. No download or external provider.
            from src.infra.services.reader_process_environment import reader_environment
            self._private_temp=tempfile.TemporaryDirectory(prefix="serapeum-local-runtime-")
            env=reader_environment(exe,self._private_temp.name)
            paths=env["PATH"].split(os.pathsep)
            env["PATH"]=os.pathsep.join([paths[0],str(self.root/"_internal"),*paths[1:]])
            env.update(LLAMA_API_KEY=self.token,HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")
            options=runtime_launch_options(exe.parent,profile,self.backend)
            output=subprocess.DEVNULL
            if self.backend=="vulkan":
                self._runtime_log=bytearray()
                self._capture_startup=True
                output=subprocess.PIPE
            self.process=subprocess.Popen([str(exe),"-m",str(model),"--alias",ALIAS,
                    "--host","127.0.0.1","--port",str(port),"--no-webui",*options],
                    cwd=str(exe.parent),env=env,stdin=subprocess.DEVNULL,stdout=output,
                    stderr=subprocess.STDOUT if self.backend=="vulkan" else subprocess.DEVNULL,
                    creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            if self.backend=="vulkan":
                self._log_thread=threading.Thread(target=self._drain_vulkan_startup,args=(self.process,),daemon=True)
                self._log_thread.start()
                self._guard_stop=threading.Event()
                self._guard_thread=threading.Thread(target=self._guard_vulkan,args=(self.process,),daemon=True)
                self._guard_thread.start()
            deadline=time.monotonic()+timeout
            headers={"Authorization":"Bearer "+self.token}
            while time.monotonic()<deadline:
                if self.process.poll() is not None:
                    raise ValueError(self.reason if self._guard_failed else f"Local {self.backend} runtime exited ({self.process.returncode}).")
                try:
                    with local_get(self.url+"/health",headers=headers,timeout=2) as response:
                        healthy=response.status_code==200 and response.json().get("status")=="ok"
                    if healthy:
                        with local_get(self.url+"/v1/models",headers=headers,timeout=2) as response:
                            aliases=[v.get("id") for v in response.json().get("data",[])] if response.status_code==200 else []
                        with local_get(self.url+"/v1/models",timeout=2) as response:
                            protected=response.status_code in (401,403)
                        if aliases==[ALIAS] and protected:
                            if self.backend=="vulkan":
                                log=bytes(self._runtime_log).decode("utf-8",errors="replace")
                                if not qualified_vulkan_startup(log):
                                    raise ValueError("Exact qualified Vulkan direct-I/O profile not observed.")
                                if self._guard_failed:raise ValueError(self.reason)
                            self._capture_startup=False
                            self.ready=True
                            self._runtime_log.clear()
                            self.reason=f"App-owned local {self.backend.upper()} runtime ready ({model.name})."
                            logging.getLogger(__name__).info("%s",self.reason)
                            return
                        raise ValueError("Local runtime identity or authentication check failed.")
                except (OSError,TimeoutError):
                    pass
                # requests exceptions derive from OSError; an invalid
                # identity/authorization must not be retried as another server.
                time.sleep(.5)
            raise ValueError("Local runtime readiness timed out.")
        except Exception as exc:
            self.reason=str(exc)
            self.stop()

    def can_start_or_live(self):
        return self.is_live() or self._restart_permitted

    def suspend_for_source(self):
        # Only a deliberately suspended, verified live app-owned child may
        # be resumed. Unexpected exit/resource failures never auto-restart.
        if self.is_live():
            self.stop()
            if not self._guard_failed:
                self._restart_permitted=True
                self.reason="Local assistant paused for protected source processing."

    def ensure_started(self):
        if not self.is_live() and self._restart_permitted:
            self._restart_permitted=False
            self.start()
        if not self.is_live():
            if self.ready:self.reason="App-local runtime exited unexpectedly."
            raise RuntimeError(f"{self.reason} Inference held. No external fallback.")

    def is_live(self):
        return bool(self.ready and self.process is not None and self.process.poll() is None)

    def require_live(self):
        if not self.is_live():raise RuntimeError("App-local runtime unavailable; inference held. No external fallback.")

    def stop(self):
        self.ready=False
        self._capture_startup=False
        if self._guard_stop is not None:self._guard_stop.set()
        proc=self.process
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if self._guard_thread is not None and self._guard_thread is not threading.current_thread():
            self._guard_thread.join(timeout=15)
        self._guard_thread=None; self._guard_stop=None
        if self._log_thread is not None:self._log_thread.join(timeout=3)
        self._log_thread=None; self._runtime_log.clear()
        self.process=None
        self.token=None
        if self._private_temp is not None:
            try:self._private_temp.cleanup()
            except OSError:pass # Do not obscure the recorded runtime hold.
            self._private_temp=None


_SESSION=None
_RESOURCE_LEASE=threading.RLock()

@contextmanager
def deterministic_phase(cancel=None):
    """Serialize heavy original-source/fact work with managed inference.

    Never manage non-app runtimes. The model stays unloaded across adjacent
    source jobs; the next genuine inference request alone resumes it.
    """
    active=session()
    if active is None:
        yield
        return
    while not _RESOURCE_LEASE.acquire(timeout=.1):
        if cancel is not None and cancel.is_set():
            from src.infra.adapters.cancellation import CancellationError
            raise CancellationError("Source job cancelled while waiting for managed resource lease.")
    try:
        if cancel is not None and cancel.is_set():
            from src.infra.adapters.cancellation import CancellationError
            raise CancellationError("Source job cancelled before managed resource lease.")
        active.suspend_for_source()
        yield
    finally:_RESOURCE_LEASE.release()

@contextmanager
def inference_phase():
    active=session()
    if active is None:
        yield
        return
    with _RESOURCE_LEASE:
        active.ensure_started()
        yield

def start_if_required(install_root):
    global _SESSION
    if not ((Path(install_root)/MARKER).exists() or (Path(install_root)/RUNTIME_DIR).exists()):
        return None
    if _SESSION is not None:
        return _SESSION
    _SESSION=ManagedRuntime(install_root)
    # Registration precedes intake; no child/weights resident at startup.
    try:
        _payload_shape(_SESSION.root/RUNTIME_DIR)
        _SESSION.reason="Local assistant on standby; starts for approved recovery or chat."
    except (ValueError,OSError) as exc:
        _SESSION._restart_permitted=False
        _SESSION.reason=str(exc)
    return _SESSION


def session():
    return _SESSION


def stop_session():
    with _RESOURCE_LEASE:
        if _SESSION is not None:
            _SESSION._restart_permitted=False
            _SESSION.stop()


def apply_config(config):
    """Process-only highest priority; never persist endpoint or key."""
    active=session()
    if active is None:return config
    out=dict(config)
    runtime=dict(out.get("runtime") or {})
    lm=dict(out.get("lm_studio") or {})
    if active.is_live():
        runtime.update(selected_provider="lm_studio",selected_provider_mode="LM_STUDIO_MANUAL_OPENAI_COMPAT",
                       selected_chat_model=ALIAS,selected_analysis_model=ALIAS)
        lm.update(enabled=True,url=active.url,autostart_server=False,autostart_confirmed=False,
                  tokens={})
        models=dict(out.get("models") or {})
        models["n_ctx"]=active.context_tokens
        models["auto_select"]={"enabled":False}
        for role in ("chat","analysis","universal","summarization","vision"):
            models[role]={"backend":"lm_studio","model":ALIAS}
        out["models"]=models
    else:
        runtime.update(selected_provider="local_review_only",selected_provider_mode="DISABLED_LOCAL_REVIEW_ONLY",
                       selected_chat_model="",selected_analysis_model="")
        lm.update(enabled=False,autostart_server=False,autostart_confirmed=False,tokens={})
    out.update(runtime=runtime,lm_studio=lm)
    return out
