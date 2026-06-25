import base64
import io
import json
import re
import time
import urllib.error
import urllib.request
import uuid
from typing import Dict, List, Optional, Tuple

import numpy as np
import torch
from PIL import Image

try:
    import comfy.model_management as comfy_model_management
except Exception:
    comfy_model_management = None


_JSON_IMAGE_KEYS = {
    "image",
    "images",
    "image_base64",
    "imageUrl",
    "image_url",
    "b64_json",
    "base64",
    "b64",
    "result",
    "results",
    "output",
    "outputs",
    "artifacts",
    "url",
}

_BASE64_RE = re.compile(r"^[A-Za-z0-9+/=_\-\s]+$")


def _strip_and_normalize_base64(value: str) -> str:
    value = value.strip()
    if not value:
        return ""

    if value.startswith("data:") and "," in value:
        head, body = value.split(",", 1)
        body = re.sub(r"\s+", "", body)
        return f"{head},{body}"

    return re.sub(r"\s+", "", value)


def _decode_base64_bytes(value: str) -> Optional[bytes]:
    cleaned = _strip_and_normalize_base64(value)
    if not cleaned:
        return None

    payload = cleaned
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]

    payload = payload.replace("-", "+").replace("_", "/")
    payload += "=" * (-len(payload) % 4)

    try:
        return base64.b64decode(payload, validate=False)
    except Exception:
        try:
            return base64.urlsafe_b64decode(payload)
        except Exception:
            return None


def _is_image_bytes(data: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        return True
    except Exception:
        return False


def _tensor_to_png_bytes(image_tensor: torch.Tensor) -> List[bytes]:
    if image_tensor is None:
        return []

    if image_tensor.ndim == 3:
        image_tensor = image_tensor.unsqueeze(0)

    if image_tensor.ndim != 4:
        raise ValueError(f"IMAGE 输入维度不正确，期望 3D/4D 张量，实际是 {tuple(image_tensor.shape)}")

    encoded: List[bytes] = []
    for item in image_tensor:
        np_image = item.detach().cpu().clamp(0, 1).numpy()
        if np_image.shape[-1] < 3:
            raise ValueError(f"IMAGE 通道数不正确，期望 3 通道，实际是 {np_image.shape[-1]}")

        np_image = (np_image[..., :3] * 255.0).round().astype(np.uint8)
        pil_image = Image.fromarray(np_image, mode="RGB")
        buf = io.BytesIO()
        pil_image.save(buf, format="PNG")
        encoded.append(buf.getvalue())

    return encoded


def _bytes_to_tensor(image_bytes: bytes) -> torch.Tensor:
    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        arr = np.asarray(rgb, dtype=np.float32) / 255.0
        return torch.from_numpy(arr).unsqueeze(0)


def _text_to_image_bytes(image_text: str) -> bytes:
    decoded = _decode_base64_bytes(image_text)
    if decoded is None:
        raise ValueError("image_base64 不是有效的 base64 / data URI")
    if not _is_image_bytes(decoded):
        raise ValueError("image_base64 解码后不是有效图片")
    return decoded


def _encode_image_text(image_bytes: bytes, mode: str) -> str:
    payload = base64.b64encode(image_bytes).decode("ascii")
    if mode == "data_uri":
        return f"data:image/png;base64,{payload}"
    return payload


def _parse_json_object(raw_text: str) -> Optional[object]:
    try:
        return json.loads(raw_text)
    except Exception:
        return None


def _collect_image_candidates(value: object) -> List[Tuple[str, object]]:
    candidates: List[Tuple[str, object]] = []
    seen = set()

    def add(kind: str, item: object) -> None:
        key = (kind, item)
        if key not in seen:
            seen.add(key)
            candidates.append((kind, item))

    def walk(obj: object) -> None:
        if obj is None:
            return

        if isinstance(obj, list):
            for item in obj:
                walk(item)
            return

        if isinstance(obj, dict):
            for key in _JSON_IMAGE_KEYS:
                if key in obj:
                    walk(obj[key])

            for key, sub in obj.items():
                if key in _JSON_IMAGE_KEYS:
                    continue
                if isinstance(sub, (list, dict)):
                    walk(sub)
                elif isinstance(sub, str):
                    text = sub.strip()
                    if not text:
                        continue
                    if text.startswith("http://") or text.startswith("https://"):
                        add("url", text)
                    elif len(text) >= 120 and _BASE64_RE.match(text):
                        decoded = _decode_base64_bytes(text)
                        if decoded and _is_image_bytes(decoded):
                            add("bytes", decoded)
            return

        if isinstance(obj, str):
            text = obj.strip()
            if not text:
                return
            if text.startswith("http://") or text.startswith("https://"):
                add("url", text)
                return

            if len(text) >= 120 or text.startswith("data:"):
                decoded = _decode_base64_bytes(text)
                if decoded and _is_image_bytes(decoded):
                    add("bytes", decoded)

    walk(value)
    return candidates


def _download_url(url: str, headers: Dict[str, str], timeout: int) -> bytes:
    request = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _encode_multipart(
    fields: Dict[str, object],
    files: Dict[str, Tuple[str, bytes, str]],
) -> Tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = io.BytesIO()
    crlf = b"\r\n"

    def write_line(text: str) -> None:
        body.write(text.encode("utf-8"))
        body.write(crlf)

    def escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"')

    for name, value in fields.items():
        write_line(f"--{boundary}")
        write_line(f'Content-Disposition: form-data; name="{escape(str(name))}"')
        body.write(crlf)
        body.write(str(value).encode("utf-8"))
        body.write(crlf)

    for name, (filename, file_bytes, content_type) in files.items():
        write_line(f"--{boundary}")
        write_line(
            f'Content-Disposition: form-data; name="{escape(str(name))}"; filename="{escape(filename)}"'
        )
        write_line(f"Content-Type: {content_type}")
        body.write(crlf)
        body.write(file_bytes)
        body.write(crlf)

    write_line(f"--{boundary}--")
    return body.getvalue(), f"multipart/form-data; boundary={boundary}"


def _http_post(url: str, payload: bytes, headers: Dict[str, str], timeout: int) -> Tuple[bytes, str, Dict[str, str]]:
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "")
            return response.read(), content_type, dict(response.headers.items())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"API 返回 HTTP {exc.code}: {body[:1500]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"请求 API 失败: {exc.reason}") from exc


class ThirdPartyImageGen:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": "", "label": "提示词"}),
                "api_url": ("STRING", {"default": "", "label": "API地址"}),
                "api_key": ("STRING", {"default": "", "label": "API Key"}),
                "model": ("STRING", {"default": "", "label": "模型名称"}),
                "aspect_ratio": (
                    ["16:9", "4:3", "3:4", "9:16", "1:1", "21:9"],
                    {"default": "16:9", "label": "比例"},
                ),
                "image_size": (["1k", "2k", "4k"], {"default": "2k", "label": "图幅"}),
            },
            "optional": {
                "trigger_value": ("INT", {"default": 1, "min": 0, "max": 1, "step": 1, "display": "number", "label": "触发值"}),
                "delay_seconds": ("INT", {"default": 0, "min": 0, "max": 600, "step": 1, "display": "number", "label": "延迟秒数"}),
                "stop_trigger": ("STRING", {"multiline": False, "default": "", "forceInput": False, "label": "停止触发"}),
                "image": ("IMAGE",),
                "image_base64": ("STRING", {"multiline": True, "default": "", "label": "Base64图片"}),
                "request_mode": (["json", "multipart"],),
                "image_payload_format": (["raw_base64", "data_uri"],),
                "api_key_header": ("STRING", {"default": "Authorization"}),
                "api_key_prefix": ("STRING", {"default": "Bearer "}),
                "image_field_name": ("STRING", {"default": "image"}),
                "prompt_field_name": ("STRING", {"default": "prompt"}),
                "model_field_name": ("STRING", {"default": "model"}),
                "aspect_field_name": ("STRING", {"default": "aspect_ratio"}),
                "size_field_name": ("STRING", {"default": "size"}),
                "extra_headers_json": ("STRING", {"multiline": True, "default": ""}),
                "extra_payload_json": ("STRING", {"multiline": True, "default": ""}),
                "timeout_seconds": ("INT", {"default": 120, "min": 1, "max": 3600, "step": 1}),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "INT")
    RETURN_NAMES = ("image", "status", "failed")
    FUNCTION = "execute"
    CATEGORY = "API/Third Party"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("NaN")

    def _empty_image(self) -> torch.Tensor:
        return torch.zeros((1, 64, 64, 3), dtype=torch.float32)

    def _wrap(self, image: torch.Tensor, message: str, failed: int):
        return {"ui": {"string": [message]}, "result": (image, message, failed)}

    def _sleep_with_interrupt(self, seconds: int) -> None:
        total = max(0, int(seconds))
        for _ in range(total):
            if comfy_model_management is not None and hasattr(comfy_model_management, "throw_exception_if_processing_interrupted"):
                comfy_model_management.throw_exception_if_processing_interrupted()
            time.sleep(1)

    def _build_headers(
        self,
        api_key: str,
        api_key_header: str,
        api_key_prefix: str,
        extra_headers_json: str,
    ) -> Dict[str, str]:
        headers: Dict[str, str] = {}

        if api_key.strip():
            headers[api_key_header.strip() or "Authorization"] = f"{api_key_prefix}{api_key}".strip()

        extra_headers_json = extra_headers_json.strip()
        if extra_headers_json:
            extra_headers = json.loads(extra_headers_json)
            if not isinstance(extra_headers, dict):
                raise ValueError("extra_headers_json 必须是 JSON 对象")
            for key, value in extra_headers.items():
                headers[str(key)] = str(value)

        return headers

    def _build_payload_fields(
        self,
        prompt: str,
        model: str,
        aspect_ratio: str,
        image_size: str,
        prompt_field_name: str,
        model_field_name: str,
        aspect_field_name: str,
        size_field_name: str,
        extra_payload_json: str,
    ) -> Dict[str, object]:
        payload: Dict[str, object] = {
            prompt_field_name or "prompt": prompt,
            model_field_name or "model": model,
            aspect_field_name or "aspect_ratio": aspect_ratio,
            size_field_name or "size": image_size,
        }

        extra_payload_json = extra_payload_json.strip()
        if extra_payload_json:
            extra_payload = json.loads(extra_payload_json)
            if not isinstance(extra_payload, dict):
                raise ValueError("extra_payload_json 必须是 JSON 对象")
            payload.update(extra_payload)

        return payload

    def _source_images(
        self,
        image: Optional[torch.Tensor],
        image_base64: str,
        image_payload_format: str,
    ) -> List[Tuple[Optional[bytes], Optional[str]]]:
        if image is not None:
            batches: List[Tuple[Optional[bytes], Optional[str]]] = []
            for image_bytes in _tensor_to_png_bytes(image):
                batches.append(
                    (
                        image_bytes,
                        _encode_image_text(image_bytes, image_payload_format),
                    )
                )
            return batches

        image_base64 = image_base64.strip()
        if image_base64:
            image_bytes = _text_to_image_bytes(image_base64)
            return [(image_bytes, _encode_image_text(image_bytes, image_payload_format))]

        return [(None, None)]

    def _call_once(
        self,
        api_url: str,
        headers: Dict[str, str],
        payload_fields: Dict[str, object],
        image_bytes: Optional[bytes],
        image_text: Optional[str],
        request_mode: str,
        image_field_name: str,
        timeout_seconds: int,
    ) -> List[torch.Tensor]:
        if request_mode == "multipart":
            fields = dict(payload_fields)
            files: Dict[str, Tuple[str, bytes, str]] = {}
            if image_bytes is not None:
                files[image_field_name or "image"] = ("image.png", image_bytes, "image/png")
            payload, content_type = _encode_multipart(fields, files)
            post_headers = {**headers, "Content-Type": content_type}
        else:
            fields = dict(payload_fields)
            if image_text is not None:
                fields[image_field_name or "image"] = image_text
            payload = json.dumps(fields, ensure_ascii=False).encode("utf-8")
            post_headers = {**headers, "Content-Type": "application/json"}

        raw, content_type, _response_headers = _http_post(
            api_url,
            payload,
            post_headers,
            timeout_seconds,
        )

        images: List[torch.Tensor] = []

        content_type_main = (content_type or "").split(";", 1)[0].strip().lower()
        if content_type_main.startswith("image/"):
            images.append(_bytes_to_tensor(raw))
            return images

        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            raise RuntimeError("API 返回为空，且不是图片二进制内容")

        decoded_json = _parse_json_object(text)
        if decoded_json is not None:
            for kind, item in _collect_image_candidates(decoded_json):
                if kind == "bytes":
                    images.append(_bytes_to_tensor(item))
                elif kind == "url":
                    downloaded = _download_url(item, headers, timeout_seconds)
                    if _is_image_bytes(downloaded):
                        images.append(_bytes_to_tensor(downloaded))

        if images:
            return images

        maybe_image_bytes = _decode_base64_bytes(text)
        if maybe_image_bytes and _is_image_bytes(maybe_image_bytes):
            return [_bytes_to_tensor(maybe_image_bytes)]

        raise RuntimeError(
            "API 响应中没有找到可用图片。"
            f"Content-Type={content_type_main or 'unknown'}，返回前 500 字符: {text[:500]}"
        )

    def execute(
        self,
        prompt: str,
        api_url: str,
        api_key: str,
        model: str,
        aspect_ratio: str,
        image_size: str,
        trigger_value: int = 1,
        delay_seconds: int = 0,
        stop_trigger: str = "",
        image: Optional[torch.Tensor] = None,
        image_base64: str = "",
        request_mode: str = "json",
        image_payload_format: str = "raw_base64",
        api_key_header: str = "Authorization",
        api_key_prefix: str = "Bearer ",
        image_field_name: str = "image",
        prompt_field_name: str = "prompt",
        model_field_name: str = "model",
        aspect_field_name: str = "aspect_ratio",
        size_field_name: str = "size",
        extra_headers_json: str = "",
        extra_payload_json: str = "",
        timeout_seconds: int = 120,
    ):
        if trigger_value == 0:
            return self._wrap(self._empty_image(), "Bypassed (Trigger Disabled)", 0)

        if stop_trigger and str(stop_trigger).strip():
            return self._wrap(self._empty_image(), "Execution Skipped (Stop Trigger)", 0)

        if delay_seconds > 0:
            self._sleep_with_interrupt(delay_seconds)

        api_url = api_url.strip()
        if not api_url:
            return self._wrap(self._empty_image(), "API URL 不能为空", 1)
        if not api_url.startswith(("http://", "https://")):
            return self._wrap(self._empty_image(), "API URL 必须以 http:// 或 https:// 开头", 1)
        if not prompt or not str(prompt).strip():
            return self._wrap(self._empty_image(), "提示词不能为空", 1)

        try:
            headers = self._build_headers(
                api_key=api_key,
                api_key_header=api_key_header,
                api_key_prefix=api_key_prefix,
                extra_headers_json=extra_headers_json,
            )
            payload_fields = self._build_payload_fields(
                prompt=prompt,
                model=model,
                aspect_ratio=aspect_ratio,
                image_size=image_size,
                prompt_field_name=prompt_field_name,
                model_field_name=model_field_name,
                aspect_field_name=aspect_field_name,
                size_field_name=size_field_name,
                extra_payload_json=extra_payload_json,
            )
            source_images = self._source_images(image, image_base64, image_payload_format)
        except Exception as exc:
            return self._wrap(self._empty_image(), f"Config Error: {exc}", 1)

        if not source_images:
            source_images = [(None, None)]

        output_images: List[torch.Tensor] = []
        try:
            for image_bytes, image_text in source_images:
                output_images.extend(
                    self._call_once(
                        api_url=api_url,
                        headers=headers,
                        payload_fields=payload_fields,
                        image_bytes=image_bytes,
                        image_text=image_text,
                        request_mode=request_mode,
                        image_field_name=image_field_name,
                        timeout_seconds=timeout_seconds,
                    )
                )
        except Exception as exc:
            return self._wrap(self._empty_image(), f"API Error: {exc}", 1)

        if not output_images:
            return self._wrap(self._empty_image(), "API 未返回可用图片", 1)

        try:
            image_out = torch.cat(output_images, dim=0)
        except Exception:
            image_out = output_images[0]

        return self._wrap(image_out, f"Success ({len(output_images)})", 0)


NODE_CLASS_MAPPINGS = {
    "ThirdPartyImageGen": ThirdPartyImageGen,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "ThirdPartyImageGen": "第三方API生图",
}
