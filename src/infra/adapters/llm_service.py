# -*- coding: utf-8 -*-
# Copyright (c) 2025 Ahmed Gaballa
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
llm_service.py — Unified LLM interface for SerapeumAI
-----------------------------------------------------

Supports:
    • LM Studio publish runtime via local REST/OpenAI-compatible API
    • Legacy embedded llama-cpp-python (single-model / universal VLM)
    • Vision capabilities (multimodal)
    • Best-effort strict JSON helper

Exposes:
    LLMService.chat(...)
    LLMService.chat_json(...)
    LLMService.analyze_image(...)
"""

from __future__ import annotations

import json
import os
import logging
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Check if llama-cpp-python is available (legacy mode only)
try:
    from llama_cpp import Llama  # noqa: F401
    _HAS_LLAMA_CPP = True
except Exception:
    _HAS_LLAMA_CPP = False


DEFAULT_MODEL_PATH = "models/Qwen2-VL-7B-Instruct-Q6_K_L.gguf"
DEFAULT_CONTEXT_WINDOW = 4096
DEFAULT_GPU_LAYERS = 33  # 0 = CPU only, 33 = full GPU offload for 7B model


class LLMService:
    def __init__(
        self,
        db=None,
        *,
        global_db=None,
        model_path: str = None,
        use_gpu: bool = True,
        n_gpu_layers: int = None,
        n_ctx: int = DEFAULT_CONTEXT_WINDOW,
        verbose: bool = False,
    ):
        """
        Initialize LLM service with LM Studio or legacy llama-cpp-python.

        Args:
            db: Project database manager (optional)
            global_db: Global database manager (for shared benchmarks/prefs)
            model_path: Path to GGUF model file (legacy mode only)
            use_gpu: Enable GPU acceleration (legacy mode only)
            n_gpu_layers: Number of layers to offload to GPU (legacy mode only)
            n_ctx: Context window size (legacy mode only)
            verbose: Enable llama.cpp debug logging (legacy mode only)
        """
        from src.infra.config.configuration_manager import get_config

        self.db = db
        self.global_db = global_db
        self.router = None
        self.lm_studio = None
        self.llm = None
        self._get_model = None

        config = get_config()

        # Check the selected provider
        selected_provider = str(config.get("runtime.selected_provider") or "").strip().lower()
        if not selected_provider:
            # Fallback to legacy lm_studio.enabled flag if new setting isn't set
            lm_config = config.get_section("lm_studio") or {}
            if bool(lm_config.get("enabled", False)):
                selected_provider = "lm_studio"
            else:
                selected_provider = "legacy_llama_cpp"

        # A dormant managed session is still the only permitted inference
        # provider. Its actual authenticated binding is refreshed on demand.
        from src.infra.services.managed_runtime import session
        self._managed_session=session()
        self._managed_binding=None
        if self._managed_session is not None:selected_provider="lm_studio"
        self.selected_provider = selected_provider
        self.use_lm_studio = (selected_provider == "lm_studio")

        if self.use_lm_studio:
            # Use LM Studio v1 API + model router (auto benchmark selection)
            from src.infra.adapters.lm_studio_service import LMStudioService
            from src.infra.adapters.model_router import ModelRouter

            self.lm_studio = LMStudioService(config, db=self.db)

            # Router uses global_db for benchmarks/preferences if available, falls back to project db
            target_db = global_db or db
            self.router = ModelRouter(target_db, self.lm_studio, config=config) if target_db else None

            self.model = "lm-studio"
            logger.info("[LLMService] Using LM Studio publish runtime (single generative model, separate embeddings)")
            return

        if self.selected_provider == "local_review_only":
            self.model = "local_review_only"
            logger.info("[LLMService] Initialized in local-only review mode (AI features disabled)")
            return

        # Legacy mode / Embedded mode: llama-cpp-python
        if not _HAS_LLAMA_CPP:
            raise ImportError(
                "llama-cpp-python not installed (required for embedded mode). "
                "Select LM Studio/local review mode or install the dependency outside SerapeumAI."
            )

        # Legacy: Unified Single Model Architecture
        from .model_manager import get_model_for_task

        self._get_model = get_model_for_task
        self.model = "universal-vlm"
        self.use_gpu = use_gpu

        # Legacy knobs (kept for signature compatibility; actual values are applied in ModelManager)
        self._legacy_model_path = model_path or DEFAULT_MODEL_PATH
        self._legacy_n_ctx = int(n_ctx or DEFAULT_CONTEXT_WINDOW)
        self._legacy_n_gpu_layers = int(n_gpu_layers if n_gpu_layers is not None else DEFAULT_GPU_LAYERS)
        self._legacy_verbose = bool(verbose)

        logger.info("[LLMService] Initialized in embedded llama.cpp mode (single-model)")

    def _resolve_gguf_path(self, model_name: str) -> str:
        if not model_name:
            return ""
        candidate = Path(os.path.expandvars(os.path.expanduser(model_name)))
        if candidate.exists():
            return str(candidate.resolve())

        from src.infra.config.configuration_manager import get_config
        from src.infra.services.runtime_provider_discovery import configured_gguf_search_dirs

        config = get_config()
        name_lower = model_name.lower().strip()
        for base_dir in configured_gguf_search_dirs(config):
            if not base_dir.exists() or not base_dir.is_dir():
                continue
            direct_path = base_dir / model_name
            if direct_path.exists() and direct_path.is_file():
                return str(direct_path.resolve())
            for path in base_dir.rglob("*.gguf"):
                if path.name.lower() == name_lower:
                    return str(path.resolve())
                if path.stem.lower() == name_lower:
                    return str(path.resolve())
        return str(configured_gguf_search_dirs(config)[0] / model_name)

    def _get_model_name_for_task(self, task_type: str) -> str:
        from src.infra.config.configuration_manager import get_config
        config = get_config()
        if task_type in ("analysis", "reasoning", "entity_extraction", "summarization"):
            model = config.get("runtime.selected_analysis_model") or config.get("models.analysis.model")
        else:
            model = config.get("runtime.selected_chat_model") or config.get("models.chat.model")
        if not model or model == "auto":
            model = self._legacy_model_path
        return model

    def load_model(self, task_type: str = "universal"):
        """Explicitly trigger model loading."""
        if self.use_lm_studio:
            logger.info("[LLMService] LM Studio mode - models managed by server")
            return None
        if self.selected_provider == "local_review_only":
            logger.info("[LLMService] Local review only mode - no model to load")
            return None
        model_name = self._get_model_name_for_task(task_type)
        resolved_path = self._resolve_gguf_path(model_name)
        return self._get_model(task_type, model_path=resolved_path, auto_load=True)

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    def _extract_message_content(self, resp: Any) -> str:
        """
        Extract assistant text from:
        - OpenAI-like dict {"choices":[{"message":{"content":...}}]}
        - dict {"content": "..."} (some adapters)
        - raw string
        """
        if isinstance(resp, dict):
            c = resp.get("content")
            if isinstance(c, str) and c.strip():
                return c.strip()

            choices = resp.get("choices")
            if isinstance(choices, list) and choices:
                msg = choices[0].get("message", {})
                if isinstance(msg, dict):
                    return str(msg.get("content", "")).strip()

        if isinstance(resp, str):
            return resp.strip()

        return str(resp).strip()

    def _cancel_requested(self, cancellation_token) -> bool:
        """Best-effort cancellation check without assuming a specific token API."""
        if not cancellation_token:
            return False

        if hasattr(cancellation_token, "is_cancelled"):
            try:
                return bool(cancellation_token.is_cancelled())
            except Exception:
                return False

        if hasattr(cancellation_token, "is_set"):
            try:
                return bool(cancellation_token.is_set())
            except Exception:
                return False

        if hasattr(cancellation_token, "check"):
            try:
                out = cancellation_token.check()
                return bool(out) if isinstance(out, bool) else False
            except Exception:
                return True

        return False

    def _inference_lock_ctx(self):
        """
        Return a context manager for the global inference lock if present,
        otherwise a no-op context manager.
        """
        try:
            from .model_manager import ModelManager  # local module
        except Exception:
            ModelManager = None  # type: ignore

        lock_obj = None

        if ModelManager is not None:
            try:
                inst = ModelManager()
                lock_obj = getattr(inst, "inference_lock", None)
            except Exception:
                lock_obj = None

            if lock_obj is None:
                lock_obj = getattr(ModelManager, "inference_lock", None)

        return lock_obj if lock_obj is not None else nullcontext()

    # ------------------------------------------------------------------ #
    # Core Chat
    # ------------------------------------------------------------------ #

    def _refresh_managed_binding(self):
        active=getattr(self,"_managed_session",None)
        if active is None:return
        active.require_live()
        binding=(active.url,active.token)
        if self._managed_binding==binding:return
        from src.infra.config.configuration_manager import get_config
        from src.infra.adapters.lm_studio_service import LMStudioService
        from src.infra.adapters.model_router import ModelRouter
        config=get_config()
        self.lm_studio=LMStudioService(config,db=self.db)
        target_db=self.global_db or self.db
        self.router=ModelRouter(target_db,self.lm_studio,config=config) if target_db else None
        self._managed_binding=binding

    def chat(self, **kwargs) -> Any:
        from src.utils.hardening import llm_circuit
        if getattr(self,"_managed_session",None) is None:
            return llm_circuit(self._chat_core)(**kwargs)
        from src.infra.services.managed_runtime import inference_phase
        if kwargs.get("stream"):
            def protected_stream():
                # Retain the lease until response consumption/cancellation.
                with inference_phase():
                    self._refresh_managed_binding()
                    yield from llm_circuit(self._chat_core)(**kwargs)
            return protected_stream()
        with inference_phase():
            self._refresh_managed_binding()
            return llm_circuit(self._chat_core)(**kwargs)

    def _chat_core(
        self,
        *,
        messages: List[Dict[str, Any]],
        task_type: str = "universal",
        temperature: float = 0.3,
        top_p: float = 0.92,
        max_tokens: int = 1024,
        stream: bool = False,
        model: Optional[str] = None,  # explicit override (LM Studio mode)
        timeout: Optional[int] = None,  # accepted for compatibility
        cancellation_token=None,
        **extra,
    ) -> Any:
        """
        Internal core chat implementation.
        """
        import time as _time

        extra = dict(extra or {})
        extra.pop("extra", None)
        extra.pop("cancellation_token", None)
        extra.pop("timeout", None)

        if self.selected_provider == "local_review_only":
            raise RuntimeError("Inference refused: Active provider is local_review_only (AI features disabled).")

        # LM Studio mode
        if self.use_lm_studio:
            return self._chat_lm_studio(
                messages=messages,
                task_type=task_type,
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens,
                stream=stream,
                model=model,
                **extra,
            )

        # Legacy mode
        from src.infra.telemetry.llm_logger import get_llm_logger
        from src.utils.retry import retry, RetryStrategy
        from src.analysis_engine.health_tracker import get_health_tracker

        llm_logger = get_llm_logger()
        start_time = _time.time()

        # Optional dynamic task profiles (kept)
        if task_type == "analysis":
            if temperature == 0.7:
                temperature = 0.1
            if top_p == 0.95:
                top_p = 0.1
        elif task_type == "vision":
            if max_tokens == 1000:
                max_tokens = 2000

        user_prompt_log = ""
        try:
            # Resolve the model path based on the task type
            model_name = self._get_model_name_for_task(task_type)
            resolved_path = self._resolve_gguf_path(model_name)
            model_obj = self._get_model(task_type, model_path=resolved_path, auto_load=True)
            if not model_obj:
                raise RuntimeError(f"Embedded model failed to load from path: {resolved_path}")

            inference_messages = messages  # keep multimodal list intact

            # Prepare user prompt log (text only)
            for m in messages:
                if m.get("role") == "user":
                    content = m.get("content", "")
                    if isinstance(content, list):
                        parts = [
                            x.get("text", "")
                            for x in content
                            if isinstance(x, dict) and x.get("type") == "text"
                        ]
                        user_prompt_log = " ".join(parts)
                    else:
                        user_prompt_log = str(content)

            call_id = llm_logger.log_call(
                task_type=task_type,
                model=self.model,
                system_prompt=next((m.get("content") for m in messages if m.get("role") == "system"), "") or "",
                user_prompt=user_prompt_log,
                temperature=temperature,
                max_tokens=max_tokens,
                context_length=0,
                metadata=extra,
            )

            llama_kwargs = dict(extra or {})
            llama_kwargs.pop("response_format", None)

            # --- STREAMING PATH ---
            if stream:

                def _stream_generator():
                    full_content: List[str] = []
                    ok = True
                    try:
                        with self._inference_lock_ctx():
                            response_gen = model_obj.create_chat_completion(
                                messages=inference_messages,
                                temperature=float(temperature),
                                top_p=float(top_p),
                                max_tokens=int(max_tokens),
                                stream=True,
                                **(llama_kwargs or {}),
                            )

                            for chunk in response_gen:
                                if self._cancel_requested(cancellation_token):
                                    logger.info("[LLMService] Generation cancelled by user.")
                                    break

                                delta = (
                                    (chunk.get("choices") or [{}])[0].get("delta", {})
                                    if isinstance(chunk, dict)
                                    else {}
                                )
                                content = delta.get("content", "")
                                if content:
                                    full_content.append(content)
                                    yield content

                    except Exception as e:
                        ok = False
                        logger.error(f"[LLMService] Streaming error: {e}")
                        yield f"\n[Error: {e}]"
                    finally:
                        duration = _time.time() - start_time
                        llm_logger.log_response(
                            call_id=call_id,
                            response={"content": "".join(full_content)},
                            duration_seconds=duration,
                            success=ok,
                        )
                        try:
                            get_health_tracker().record_metric("llm_latency", duration, {"task_type": task_type})
                        except Exception:
                            pass

                return _stream_generator()

            # --- STANDARD BLOCKING PATH ---

            @retry(
                max_attempts=3,
                strategy=RetryStrategy.EXPONENTIAL,
                base_delay=2.0,
                max_delay=10.0,
                on_retry=lambda attempt, err: logger.warning(f"[LLMService] Retry {attempt}/3: {err}"),
            )
            def _call_with_retry():
                if self._cancel_requested(cancellation_token):
                    raise RuntimeError("Operation cancelled before start")

                with self._inference_lock_ctx():
                    return model_obj.create_chat_completion(
                        messages=inference_messages,
                        temperature=float(temperature),
                        top_p=float(top_p),
                        max_tokens=int(max_tokens),
                        stream=False,
                        **(llama_kwargs or {}),
                    )

            response = _call_with_retry()
            duration = _time.time() - start_time
            response_content = self._extract_message_content(response)

            # Optional DB audit log
            if self.db and task_type in ["vision", "analysis"]:
                try:
                    self.db.log_vlm_call(
                        task_type=task_type,
                        system_prompt=next((m.get("content") for m in messages if m.get("role") == "system"), "") or "",
                        user_prompt=user_prompt_log,
                        response_raw=response_content,
                        duration_ms=int(duration * 1000),
                        model=self.model,
                        status="success",
                        error_msg=None,
                    )
                except Exception as db_err:
                    logger.debug(f"[LLMService] Failed to log to audit trail: {db_err}")

            llm_logger.log_response(
                call_id=call_id,
                response=response,
                duration_seconds=duration,
                success=True,
                tokens_used=response.get("usage", {}) if isinstance(response, dict) else None,
            )
            try:
                get_health_tracker().record_metric("llm_latency", duration, {"task_type": task_type})
            except Exception:
                pass

            return response

        except Exception as e:
            duration = _time.time() - start_time

            if self.db and task_type in ["vision", "analysis"]:
                try:
                    self.db.log_vlm_call(
                        task_type=task_type,
                        system_prompt=next((m.get("content") for m in messages if m.get("role") == "system"), "") or "",
                        user_prompt=user_prompt_log,
                        response_raw="",
                        duration_ms=int(duration * 1000),
                        model=self.model,
                        status="error",
                        error_msg=str(e),
                    )
                except Exception:
                    pass

            try:
                if "call_id" in locals():
                    llm_logger.log_response(
                        call_id=call_id,
                        response=None,
                        duration_seconds=duration,
                        success=False,
                        error=str(e),
                    )
            except Exception:
                pass

            return {
                "choices": [{"message": {"content": f"[llm.error] {type(e).__name__}: {e}"}}],
                "error": str(e),
            }

    # ------------------------------------------------------------------ #
    # Strict JSON
    # ------------------------------------------------------------------ #

    def chat_json(
        self,
        *,
        system: str,
        user: str,
        schema: Optional[Dict[str, Any]] = None,
        schema_hint: str = None,
        enforce_transport_schema: bool = False,
        max_tokens: int = 1000,
        temperature: float = 0.2,
        timeout: int = 120,
        task_type: str = "analysis",
    ) -> Optional[Dict[str, Any]]:
        """
        Best-effort JSON helper for analysis / tooling calls.

        Behavior:
        - Strengthens the system prompt to demand raw JSON.
        - If `schema` is provided, includes it in the system prompt for guidance.
        - Cleans markdown fences and extracts the JSON object between the first '{' and last '}'.
        """
        base_system = (system or "").strip()

        if schema:
            schema_str = json.dumps(schema, indent=2, ensure_ascii=False)
            base_system += (
                "\n\nYou MUST respond with JSON matching this exact schema:\n"
                f"```json\n{schema_str}\n```"
            )
        if schema_hint:
            base_system += f"\n\nJSON SCHEMA HINT:\n{schema_hint.strip()}"

        json_system = (
            base_system
            + "\n\nCRITICAL:\n"
            "- Respond with a SINGLE JSON object only.\n"
            "- No markdown code fences.\n"
            "- No explanations, comments, or prose.\n"
            "- Do NOT add any keys outside the requested JSON shape."
        )

        options = {}
        if enforce_transport_schema and schema and self.use_lm_studio:
            options["response_format"] = {"type":"json_schema","json_schema":{
                "name":"engineering_result","strict":True,"schema":schema}}
        resp = self.chat(
            messages=[
                {"role": "system", "content": json_system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            task_type=task_type,
            **options,
        )

        txt = self._extract_message_content(resp)
        if not txt:
            return None

        raw = str(txt)
        cleaned = raw.strip()

        # Strip markdown code fences if present
        if cleaned.startswith("```"):
            parts = cleaned.split("```")
            if len(parts) >= 2:
                cleaned = parts[1]
            cleaned = cleaned.lstrip()
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:]
        cleaned = cleaned.strip()

        # Fast path
        try:
            return json.loads(cleaned)
        except Exception:
            pass

        # Extract { ... } span
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        candidate = cleaned[start:end + 1] if (start != -1 and end != -1 and end > start) else cleaned

        # Trailing comma repair
        import re
        candidate = re.sub(r",\s*\}", "}", candidate)
        candidate = re.sub(r",\s*\]", "]", candidate)

        try:
            return json.loads(candidate)
        except Exception:
            pass

        tail = candidate.rfind("}")
        if tail != -1:
            candidate2 = candidate[:tail + 1]
            try:
                return json.loads(candidate2)
            except Exception:
                pass

        logger.warning("[LLMService] JSON parse failed")
        logger.debug(f"[LLMService] Raw text (first 200 chars): {raw[:200]}")
        return None

    # ------------------------------------------------------------------ #
    # Vision (Image Analysis)
    # ------------------------------------------------------------------ #

    def analyze_image(
        self,
        *,
        image_path: str,
        prompt: str = "Describe this image in detail.",
        max_tokens: int = 500,
        temperature: float = 0.7,
    ) -> str:
        """
        Analyze an image using vision capabilities.
        Works in both LM Studio mode and legacy embedded mode.
        """
        if not os.path.exists(image_path):
            return f"[error] Image not found: {image_path}"

        try:
            import base64

            with open(image_path, "rb") as f:
                img_b64 = base64.b64encode(f.read()).decode("ascii")

            messages = [
                {
                    "role": "system",
                    "content": (
                        "You are a vision AI that analyzes document images. "
                        "Describe what you see in the image based on the user's request. "
                        "Be factual and concise."
                    ),
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                    ],
                },
            ]

            if self.use_lm_studio:
                resp = self.chat(
                    messages=messages,
                    task_type="vision",
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=False,
                )
                return self._extract_message_content(resp)

            model_obj = self._get_model("vision", model_path=self._legacy_model_path, auto_load=True)
            if not model_obj:
                return "[error] Failed to load vision model."

            with self._inference_lock_ctx():
                response = model_obj.create_chat_completion(
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )

            return self._extract_message_content(response)

        except Exception as e:
            logger.error(f"[LLMService] Vision analysis failed: {e}")
            return f"Error analyzing image: {e}"

    # ------------------------------------------------------------------ #
    # LM Studio chat path
    # ------------------------------------------------------------------ #

    def verify_runtime_ready(self, task_type: str = "analysis", model: Optional[str] = None) -> Dict[str, Any]:
        """Validate the local runtime contract before launching a larger workflow."""
        from src.infra.services.managed_runtime import inference_phase
        with inference_phase():
            self._refresh_managed_binding()
            return self._verify_runtime_ready_core(task_type,model)

    def _verify_runtime_ready_core(self,task_type,model):
        if self.selected_provider == "local_review_only":
            raise RuntimeError("Verification failed: Local review only provider is selected (AI capabilities are disabled).")

        if not self.use_lm_studio or not self.lm_studio:
            # Embedded / legacy_llama_cpp mode
            try:
                from llama_cpp import Llama
            except ImportError:
                raise ImportError("llama-cpp-python package is not installed.")

            model_name = model or self._get_model_name_for_task(task_type)
            resolved_path = self._resolve_gguf_path(model_name)
            if not os.path.exists(resolved_path):
                raise FileNotFoundError(f"Model file not found: {resolved_path}")

            return {"ok": True, "mode": "legacy", "model_path": resolved_path}

        chosen_model: Optional[str] = model
        if not chosen_model and self.router:
            chosen_model = self.router.get_best_model(task_type)

        contract = self.lm_studio.verify_chat_runtime(
            target_model=chosen_model,
            require_stateful=False,
        )
        contract["ok"] = True
        return contract

    def _chat_lm_studio(
        self,
        messages: List[Dict[str, Any]],
        task_type: str,
        temperature: float,
        top_p: float,
        max_tokens: int,
        stream: bool,
        model: Optional[str] = None,  # explicit override
        **extra,
    ) -> Any:
        """
        LM Studio chat with intelligent model routing and telemetry.
        """
        import time as _time

        # Keep profiles aligned with BenchmarkService + your pipeline semantics
        profile_map = {
            "vision": "vision_classification",
            "vision_drawing": "vision_extraction",
            "vision_classification": "vision_classification",
            "vlm": "vision_classification",
            "analysis": "qa",
            "reasoning": "qa",
            "qa": "qa",
            "chat": "qa",
            "entity_extraction": "entity_extraction",
            "summarization": "summarization",
            "summary": "summarization",
            "creative_writing": "creative_writing",
            "creative": "creative_writing",
            "universal": "qa",
        }
        profile = profile_map.get((task_type or "qa").strip().lower(), "qa")

        chosen_model: Optional[str] = model  # explicit override wins
        status: Dict[str, Any] = {}

        # If no explicit model, use router selection
        if not chosen_model and self.router:
            chosen_model = self.router.get_best_model(task_type)

        # Validate runtime contract first, then load only if native model management is available.
        contract = self.lm_studio.verify_chat_runtime(
            target_model=chosen_model,
            require_stateful=False,
        ) if self.lm_studio else {"resolved_model": chosen_model}
        chosen_model = contract.get("resolved_model") or chosen_model

        try:
            status = self.lm_studio.get_status() or {}
            current_model = (status.get("model") or "").strip()
            if chosen_model:
                if not status.get("loaded"):
                    raise RuntimeError(
                        f"Selected model '{chosen_model}' is not loaded. Open Re-check Runtime and load the selected session model."
                    )
                def _norm(value: str) -> str:
                    return str(value or "").strip().lower().replace("\\", "/")
                chosen_norm = _norm(chosen_model)
                current_norm = _norm(current_model)
                comparable = {
                    chosen_norm,
                    chosen_norm.split("/")[-1],
                    chosen_norm.split(":")[0],
                }
                current_equivalents = {
                    current_norm,
                    current_norm.split("/")[-1],
                    current_norm.split(":")[0],
                }
                if current_norm and comparable.isdisjoint(current_equivalents):
                    raise RuntimeError(
                        f"Selected model '{chosen_model}' is not the active LM Studio model. Current active model: '{current_model}'. Use Re-check Runtime to load the selected model."
                    )
        except Exception as e:
            logger.error(f"[LLMService] LM Studio runtime is not ready for task '{task_type}': {e}")
            raise

        start_time = _time.time()

        try:
            with self._inference_lock_ctx():
                response = self.lm_studio.chat(
                    messages=messages,
                    profile=profile,
                    model=chosen_model,  # if None, LMStudioService may use profile defaults
                    stream=stream,
                    temperature=temperature,
                    top_p=top_p,
                    max_tokens=max_tokens,
                    **(extra or {}),
                )

            # Usage logging only for non-stream responses
            if (not stream) and self.router and isinstance(response, dict):
                duration_ms = int((_time.time() - start_time) * 1000)
                usage = response.get("usage", {}) if isinstance(response.get("usage"), dict) else {}
                used_model = chosen_model or (status.get("model") if isinstance(status, dict) else None) or "unknown"

                self.router.record_usage(
                    model=used_model,
                    task_type=task_type,
                    tokens_in=int(usage.get("prompt_tokens", 0) or 0),
                    tokens_out=int(usage.get("completion_tokens", 0) or 0),
                    duration_ms=duration_ms,
                )

            return response

        except Exception as e:
            logger.error(f"[LLMService] LM Studio chat failed: {e}")
            raise

    # ------------------------------------------------------------------ #
    # Compatibility Methods (for existing code)
    # ------------------------------------------------------------------ #

    @property
    def base_url(self):
        """Compatibility property."""
        return "embedded://qwen2-vl-7b" if not self.use_lm_studio else "lmstudio://local"

    @property
    def api_key(self):
        """Compatibility property."""
        return ""
