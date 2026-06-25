# 第三方API生图 ComfyUI 节点

这个节点参考了 `ComfyUI_My_Combined_Nodes` 的输入输出风格：

- 节点内保留“触发/延迟/停止”类输入
- 输出里带状态字符串
- 出错时也返回一张占位图，避免工作流断掉

但你之前要求保留的核心内容都还在：

- 用户提示词
- 可选图片输入 `IMAGE`
- 可选 base64 图片
- API 地址
- API Key
- 模型名称
- 比例
- 图幅

## 功能

- 输入提示词
- 可选输入图片 `IMAGE`
- 可选输入 base64 图片字符串
- 可配置 API 地址、API Key、模型名、比例、图幅
- 支持 `json` 和 `multipart` 两种 POST 方式
- 支持把返回的 base64、图片 URL、或直接图片二进制转成 ComfyUI 图片输出
- 支持 `trigger_value`、`delay_seconds`、`stop_trigger`
- 输出 `IMAGE + 状态 + 失败标记`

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

- `trigger_value`：0 时跳过执行
- `delay_seconds`：执行前延迟秒数
- `stop_trigger`：非空时直接跳过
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

节点输出：

- `IMAGE`：生成结果
- `STRING`：状态文本
- `INT`：失败标记，`0` 表示成功，`1` 表示失败

## 备注

- `image` 优先于 `image_base64`
- 如果 API 返回的是图片 URL，节点会自动下载并转成图片
- 如果 API 返回的是 JSON 里的 base64，节点也会自动识别
- 失败时会返回一张 64x64 占位图，方便继续跑工作流
