# 第三方API生图 ComfyUI 节点

一个纯 Python 的 ComfyUI 自定义节点，用来把提示词和可选图片发到第三方 API，拿回图片结果并输出为 `IMAGE`。

## 功能

- 输入提示词
- 可选输入图片 `IMAGE`
- 可选输入 base64 图片字符串
- 可配置 API 地址、API Key、模型名、比例、图幅
- 支持 `json` 和 `multipart` 两种 POST 方式
- 支持把返回的 base64、图片 URL、或直接图片二进制转成 ComfyUI 图片输出

## 安装

把整个目录放到：

`ComfyUI/custom_nodes/`

然后重启 ComfyUI。

## 使用

节点名：`第三方API生图`

必填项：

- `prompt`
- `api_url`
- `api_key`
- `model`
- `aspect_ratio`
- `image_size`

可选项：

- `image`：从其他 ComfyUI 图片节点接入
- `image_base64`：直接粘贴 base64 或 `data:image/...;base64,...`
- `request_mode`：`json` 或 `multipart`
- `image_payload_format`：图片输入转成 `raw_base64` 或 `data_uri`
- `api_key_header` / `api_key_prefix`：适配不同平台的鉴权头
- `image_field_name` / `prompt_field_name` / `model_field_name` / `aspect_field_name` / `size_field_name`：适配不同 API 字段名
- `extra_headers_json` / `extra_payload_json`：补充自定义请求头和请求体

## 默认请求

默认会发类似这样的 JSON：

```json
{
  "prompt": "...",
  "model": "...",
  "aspect_ratio": "16:9",
  "size": "2k",
  "image": "base64..."
}
```

如果你的第三方平台字段名不同，直接改节点里的字段名即可。

## 返回值

节点输出 `IMAGE`，可以直接接 `PreviewImage` 或 `SaveImage`。

## 备注

- `image` 优先于 `image_base64`
- 如果 API 返回的是图片 URL，节点会自动下载并转成图片
- 如果 API 返回的是 JSON 里的 base64，节点也会自动识别
