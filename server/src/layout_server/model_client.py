"""Chat Completions 流式适配；保留真实工具调用，不展示模型内部思考。"""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
import json

import httpx


@asynccontextmanager
async def _open_stream(client, config, payload, timeout):
    # 只有连接尚未建立时可以自动重试。已发送的请求即使未收到首字也不能自动重放。
    deadline = asyncio.get_running_loop().time() + timeout
    async with AsyncExitStack() as stack:
        for attempt in range(2):
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise httpx.ConnectTimeout("连接预算耗尽")
            try:
                stream = client.stream("POST", config["base_url"] + "/chat/completions",
                    headers={"Authorization": "Bearer " + config["api_key"], "Content-Type": "application/json"},
                    json=payload, timeout=httpx.Timeout(timeout, connect=remaining if attempt else min(30, remaining)))
                response = await stack.enter_async_context(stream)
                break
            except (httpx.ConnectTimeout, httpx.ConnectError):
                if attempt or deadline - asyncio.get_running_loop().time() < 1:
                    raise
                await asyncio.sleep(.4)
        yield response


async def complete(config, messages, tools=None, on_text=None, connection_test=False):
    if not config.get("api_key") or not config.get("model"):
        raise ValueError("请先配置模型服务、模型名称和API Key")
    payload=dict(model=config["model"],messages=messages,stream=True,
                 stream_options=dict(include_usage=True),max_completion_tokens=config["max_tokens"])
    if config["model"].lower().startswith("qwen"):
        effort="none" if connection_test else config["reasoning_effort"]
        payload.update(enable_thinking=effort!="none",reasoning_effort=effort,preserve_thinking=False)
    if tools:
        payload.update(tools=tools,tool_choice="auto")
    if connection_test:
        payload["max_completion_tokens"]=512
    timeout=min(30,config["timeout_seconds"]) if connection_test else config["timeout_seconds"]
    message=dict(role="assistant",content="")
    calls={}
    usage={}
    completed=False
    try:
        async with httpx.AsyncClient(timeout=timeout,follow_redirects=False,trust_env=False) as client:
            async with _open_stream(client, config, payload, timeout) as response:
                if response.status_code!=200:
                    raw=(await response.aread()).decode("utf-8",errors="replace")[:3000]
                    detail=""
                    try:
                        error=json.loads(raw).get("error",{})
                        detail=str(error.get("message") or error.get("code") or "")[:300]
                    except (ValueError,AttributeError):
                        pass
                    detail=detail.replace(config["api_key"],"[已隐藏]")
                    raise ValueError(f"模型服务返回HTTP {response.status_code}"+("："+detail if detail else ""))
                async for line in response.aiter_lines():
                    if len(line)>2_000_000:
                        raise ValueError("模型返回的数据行超限")
                    if not line.startswith("data:"):
                        continue
                    data=line[5:].strip()
                    if data=="[DONE]":
                        completed=True
                        break
                    if not data:
                        continue
                    try:
                        event=json.loads(data)
                    except json.JSONDecodeError as error:
                        raise ValueError("模型返回了无效的流式数据") from error
                    if event.get("error"):
                        raise ValueError("模型服务在流式响应中返回错误")
                    usage=event.get("usage") or usage
                    for choice in event.get("choices",[]):
                        delta=choice.get("delta") or {}
                        content=delta.get("content")
                        if isinstance(content,str) and content:
                            message["content"]+=content
                            if on_text:
                                on_text(content)
                        for fragment in delta.get("tool_calls") or []:
                            index=fragment.get("index",0)
                            if not isinstance(index,int) or index<0 or index>32:
                                raise ValueError("模型工具调用数量异常")
                            call=calls.setdefault(index,dict(id="",type="function",function=dict(name="",arguments="")))
                            if fragment.get("id"):
                                call["id"]+=fragment["id"]
                            function=fragment.get("function") or {}
                            call["function"]["name"]+=function.get("name") or ""
                            call["function"]["arguments"]+=function.get("arguments") or ""
                            if len(call["function"]["arguments"])>128000:
                                raise ValueError("模型工具参数超限")
                        if choice.get("finish_reason"):
                            completed=True
    except asyncio.CancelledError:
        raise
    except httpx.ConnectTimeout as error:
        raise ValueError("连接模型服务超时，请检查网络后重试") from error
    except httpx.ReadTimeout as error:
        raise ValueError("等待模型回复超时，未自动重复发送请求") from error
    except httpx.TimeoutException as error:
        raise ValueError("模型请求传输超时，请稍后重试") from error
    except httpx.HTTPError as error:
        raise ValueError("模型连接失败，请核对网络、服务地址和配置") from error
    if not completed:
        raise ValueError("模型响应中断，未收到完整结束状态")
    if calls:
        message["tool_calls"]=[calls[i] for i in sorted(calls)]
        if any(not c["id"] or not c["function"]["name"] for c in message["tool_calls"]):
            raise ValueError("模型返回的工具调用缺少标识或名称")
    if not message["content"] and not calls:
        raise ValueError("模型没有返回对话内容或工具调用")
    return dict(message=message,usage=usage,model=config["model"])
