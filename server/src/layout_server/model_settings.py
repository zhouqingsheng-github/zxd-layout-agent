"""可编辑的模型配置；密钥只落在权限600的服务端文件，不进入VO。"""

from copy import deepcopy
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit

from .contracts import ModelSettingsDTO
from .storage import atomic_json, read_json


class ModelSettings:
    def __init__(self, path):
        self.path=Path(path)
        self.lock=threading.RLock()
        self.value=dict(base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",model="",
                        deep_model="",deep_reasoning_effort="high",default_mode="normal",
                        api_key="",reasoning_effort="none",timeout_seconds=180,max_tokens=8192,
                        source="尚未配置")
        if self.path.is_file():
            record=read_json(self.path)
            self.value=self._checked(record,record.get("api_key",""))
            self.value["source"]=record.get("source","客户端配置")

    @staticmethod
    def _checked(value, key):
        raw=dict(base_url=value["base_url"].strip().rstrip("/"),model=value["model"].strip(),
                 reasoning_effort=value.get("reasoning_effort","none"),
                 deep_model=value.get("deep_model","").strip(),
                 deep_reasoning_effort=value.get("deep_reasoning_effort","high"),
                 default_mode=value.get("default_mode","normal"),
                 timeout_seconds=value.get("timeout_seconds",180),max_tokens=value.get("max_tokens",8192))
        ModelSettingsDTO(**raw)
        url=urlsplit(raw["base_url"])
        if url.username or url.password or url.query or url.fragment or not url.hostname:
            raise ValueError("模型服务地址不能包含账号、查询参数或片段")
        if url.scheme!="https" and not (url.scheme=="http" and url.hostname in ("127.0.0.1","localhost","::1")):
            raise ValueError("模型服务须使用HTTPS，本机服务除外")
        if any(c.isspace() for c in raw["model"]+raw["deep_model"]):
            raise ValueError("模型名称不能包含空白字符")
        if raw["default_mode"] != "normal" and not raw["deep_model"]:
            raise ValueError("自动和深度分析模式需要填写深度模型")
        if not isinstance(key,str) or len(key)>4096 or any(c.isspace() for c in key):
            raise ValueError("模型密钥格式无效")
        return dict(raw,api_key=key)

    def snapshot(self):
        with self.lock:
            value={k:v for k,v in self.value.items() if k!="api_key"}
            value.update(has_api_key=bool(self.value["api_key"]),
                         configured=bool(self.value["api_key"] and self.value["model"]))
            return value

    def private(self):
        with self.lock:
            return deepcopy(self.value)

    def candidate(self, request):
        with self.lock:
            supplied=request.api_key.get_secret_value().strip() if request.api_key else ""
            if request.base_url.strip().rstrip("/")!=self.value["base_url"] and not supplied and not request.clear_api_key:
                raise ValueError("修改模型服务地址时请重新填写密钥，避免把旧密钥发送到其他服务")
            key="" if request.clear_api_key else supplied or self.value["api_key"]
            raw=request.model_dump(exclude={"api_key","clear_api_key"})
            # 旧客户端只发送普通模型配置，保存时保留同一服务的深度模型设置。
            if raw["base_url"].strip().rstrip("/")==self.value["base_url"]:
                for field in ("deep_model","deep_reasoning_effort","default_mode"):
                    if field not in request.model_fields_set:
                        raw[field]=self.value[field]
            return self._checked(raw,key)

    def save(self, request):
        with self.lock:
            value=self.candidate(request)
            value["source"]="客户端配置"
            atomic_json(self.path,value)
            self.path.chmod(0o600)
            self.value=value
        return self.snapshot()

    def import_legacy(self, path):
        """仅供获授权的本地迁移使用，HTTP不接受本地路径。"""
        with self.lock:
            if self.path.is_file():
                return self.snapshot()
            record=json.loads(Path(path).read_text(encoding="utf-8"))
            if record.get("version")!=2 or not isinstance(record.get("apiKey"),str):
                raise ValueError("旧版模型配置无法直接迁移")
            settings=record["settings"]
            value=self._checked(dict(base_url=settings["baseUrl"],model=settings["model"],
                                reasoning_effort=settings.get("reasoningEffort","none"),
                                timeout_seconds=settings.get("timeoutSeconds",180),
                                max_tokens=settings.get("maxCompletionTokens",8192)),record["apiKey"])
            value["source"]="已沿用旧版通义千问配置"
            atomic_json(self.path,value)
            self.path.chmod(0o600)
            self.value=value
        return self.snapshot()
