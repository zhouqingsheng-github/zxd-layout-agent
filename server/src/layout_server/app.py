"""C/S HTTP 边界：鉴权、DTO/VO、图纸服务和可取消的后台任务。"""

import asyncio
from contextlib import asynccontextmanager
import secrets

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from layout_core.model import Floor, Layout
from layout_core.validation import metrics, validate
from .contracts import (CapabilitiesVO, CanvasDecisionDTO, ChatHistoryVO, ChatMessageDTO, ChatRunVO,
                        DemolitionPreviewDTO, DemolitionPreviewVO, DrawingEditDTO,
                        ExampleVO, JobDTO, JobVO, LayoutVO, MetricsVO, ModelSettingsDTO,
                        ModelSettingsVO, ProjectVO, ResultVO, ReviewDTO, RulesUpdateDTO, SceneVO, WasteMarkDTO)
from .chat import ChatService
from .chat_tools import ChatTools
from .editing import DrawingEditor
from .jobs import JobManager
from .model_client import complete
from .model_settings import ModelSettings
from .projects import ProjectService
from .storage import Repository, read_json
from .waste_marks import update_marks


class HealthVO(BaseModel):
    status: str = "ok"
    version: str = "0.2.0"
    architecture: str = "C/S"


class VerifyVO(BaseModel):
    passed: bool
    validation: dict
    metrics: MetricsVO


class RegionVO(BaseModel):
    id: str
    area_m2: float
    bounds: list[float]
    geometry: dict
    note: str


class ModelTestVO(BaseModel):
    ok: bool
    model: str
    reply: str


def create_app(root, token, examples_root=None, origins=None):
    if not token or len(token)<32:
        raise ValueError("服务访问令牌至少32个字符")
    repository=Repository(root)
    projects=ProjectService(repository,examples_root)
    jobs=JobManager(repository)
    editor=DrawingEditor(projects)
    models=ModelSettings(repository.root/"model.json")
    chat=ChatService(projects,models,ChatTools(projects,jobs,editor))

    @asynccontextmanager
    async def lifespan(app):
        yield
        await chat.close()
        await asyncio.to_thread(jobs.close)

    app=FastAPI(title="ZXD 排房服务",version="0.2.0",docs_url=None,redoc_url=None,
                openapi_url=None,lifespan=lifespan)
    app.state.repository=repository
    app.state.projects=projects
    app.state.jobs=jobs
    app.state.editor=editor
    app.state.models=models
    app.state.chat=chat
    app.add_middleware(GZipMiddleware,minimum_size=2048)
    app.add_middleware(CORSMiddleware,allow_origins=origins or [],
                       allow_methods=["GET","POST","PUT","DELETE"],
                       allow_headers=["Authorization","Content-Type"])

    @app.middleware("http")
    async def authorize(request, call_next):
        if request.url.path.startswith("/api/") and request.method!="OPTIONS":
            provided=request.headers.get("authorization","")
            if not secrets.compare_digest(provided,"Bearer "+token):
                return JSONResponse(status_code=401,content=dict(code="401",message="服务认证失败",data=None))
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def bad_request(request, error):
        return JSONResponse(status_code=400,content=dict(code="400",message=str(error),data=None))

    @app.exception_handler(FileNotFoundError)
    async def missing(request, error):
        return JSONResponse(status_code=404,content=dict(code="404",message="项目、图纸版本或方案不存在",data=None))

    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        fields=[".".join(str(p) for p in e["loc"][1:]) for e in error.errors()]
        return JSONResponse(status_code=422,content=dict(code="422",message="参数不合法："+"、".join(fields),data=None))

    @app.get("/health",response_model=ResultVO[HealthVO])
    def health():
        return dict(data=HealthVO())

    @app.get("/api/capabilities",response_model=ResultVO[CapabilitiesVO])
    def capabilities():
        return dict(data=CapabilitiesVO(agent_enabled=models.snapshot()["configured"],tools=["list_projects","import_dxf","get_scene",
                  "auto_boundary","confirm_geometry","update_rules","inspect_unused_regions","solve_layout",
                  "refine_layout","cancel_job","verify_layout","export_dxf_copy","draw_public_area",
                  "erase_object","undo_edit","mark_safety_exit","remove_safety_exit","project_chat",
                  "inspect_layout_strategy","inspect_canvas","prepare_canvas"]))

    @app.get("/api/model/settings",response_model=ResultVO[ModelSettingsVO])
    def model_settings():
        return dict(data=models.snapshot())

    @app.put("/api/model/settings",response_model=ResultVO[ModelSettingsVO])
    def save_model(request: ModelSettingsDTO):
        if chat.busy():
            raise ValueError("助手正在回复，请先停止或完成对话后修改模型配置")
        return dict(data=models.save(request))

    @app.post("/api/model/test",response_model=ResultVO[ModelTestVO])
    async def test_model(request: ModelSettingsDTO | None=None):
        config=models.candidate(request) if request is not None else models.private()
        response=await complete(config,[dict(role="user",content="这是连接测试，请只回复：连接成功。")],connection_test=True)
        return dict(data=dict(ok=True,model=response["model"],reply=response["message"]["content"]))

    @app.get("/api/projects",response_model=ResultVO[list[ProjectVO]])
    def list_projects():
        return dict(data=repository.projects())

    @app.post("/api/projects/initialize",response_model=ResultVO[list[ProjectVO]])
    def initialize_projects():
        return dict(data=projects.initialize_workspace())

    @app.get("/api/examples",response_model=ResultVO[list[ExampleVO]])
    def list_examples():
        return dict(data=projects.examples())

    @app.post("/api/examples/{key}/import",response_model=ResultVO[ProjectVO])
    def import_example(key: str):
        return dict(data=projects.import_example(key))

    @app.post("/api/projects/import",response_model=ResultVO[ProjectVO])
    async def import_dxf(request: Request, filename: str):
        maximum=50*1024*1024
        length=request.headers.get("content-length")
        if length and (not length.isdigit() or int(length)>maximum):
            raise HTTPException(413,"单张图纸最多50MB")
        content=bytearray()
        async for chunk in request.stream():
            if len(content)+len(chunk)>maximum:
                raise HTTPException(413,"单张图纸最多50MB")
            content.extend(chunk)
        if not content:
            raise ValueError("图纸文件为空")
        return dict(data=await asyncio.to_thread(projects.import_dxf,bytes(content),filename))

    @app.get("/api/projects/{project_id}",response_model=ResultVO[ProjectVO])
    def get_project(project_id: str):
        return dict(data=repository.project(project_id))

    @app.delete("/api/projects/{project_id}",response_model=ResultVO[bool])
    async def remove_project(project_id: str):
        if chat.busy(project_id):
            raise ValueError("布局助手正在回复，请先停止或等待回复完成后再移除项目")
        projects.remove(project_id)
        return dict(data=True)

    @app.get("/api/projects/{project_id}/scene",response_model=ResultVO[SceneVO])
    def scene(project_id: str, revision_id: str | None=None):
        return dict(data=projects.scene(project_id,revision_id))

    @app.post("/api/projects/{project_id}/review",response_model=ResultVO[ProjectVO])
    def review(project_id: str, request: ReviewDTO):
        return dict(data=projects.review(project_id,request))

    @app.put("/api/projects/{project_id}/rules",response_model=ResultVO[ProjectVO])
    def update_rules(project_id: str, request: RulesUpdateDTO):
        return dict(data=projects.update_rules(project_id,request))

    @app.post("/api/projects/{project_id}/demolition-preview",response_model=ResultVO[DemolitionPreviewVO])
    def preview_demolition(project_id: str, request: DemolitionPreviewDTO):
        return dict(data=editor.preview_demolition(project_id,request))

    @app.post("/api/projects/{project_id}/edit",response_model=ResultVO[ProjectVO])
    def edit(project_id: str, request: DrawingEditDTO):
        return dict(data=editor.apply(project_id,request))

    @app.get("/api/projects/{project_id}/chat",response_model=ResultVO[ChatHistoryVO])
    def chat_history(project_id: str):
        return dict(data=chat.history(project_id))

    @app.post("/api/projects/{project_id}/chat/messages",response_model=ResultVO[ChatRunVO])
    async def chat_message(project_id: str, request: ChatMessageDTO):
        return dict(data=await chat.start(project_id,request.text,request.mode,request.reference_check,request.waste_mark))

    @app.get("/api/projects/{project_id}/chat/runs/{run_id}",response_model=ResultVO[ChatRunVO])
    def chat_run(project_id: str,run_id: str):
        return dict(data=chat.read(project_id,run_id))

    @app.post("/api/projects/{project_id}/chat/runs/{run_id}/cancel",response_model=ResultVO[ChatRunVO])
    async def cancel_chat(project_id: str,run_id: str):
        return dict(data=await chat.cancel(project_id,run_id))

    @app.post("/api/projects/{project_id}/chat/runs/{run_id}/canvas",response_model=ResultVO[ChatRunVO])
    async def decide_canvas(project_id: str,run_id: str,request: CanvasDecisionDTO):
        return dict(data=chat.decide_canvas(project_id,run_id,request))

    @app.get("/api/projects/{project_id}/layout",response_model=ResultVO[LayoutVO])
    def layout(project_id: str, result_id: str | None=None):
        return dict(data=projects.layout(project_id,result_id))

    @app.post("/api/projects/{project_id}/results/{result_id}/waste-marks",response_model=ResultVO[list[dict]])
    def edit_waste_marks(project_id: str, result_id: str, request: WasteMarkDTO):
        return dict(data=update_marks(projects.repo,project_id,result_id,request))

    @app.get("/api/projects/{project_id}/regions",response_model=ResultVO[list[RegionVO]])
    def regions(project_id: str):
        return dict(data=projects.unused_regions(project_id))

    @app.post("/api/projects/{project_id}/jobs",response_model=ResultVO[JobVO])
    def submit(project_id: str, request: JobDTO):
        return dict(data=jobs.submit(project_id,request))

    @app.get("/api/projects/{project_id}/jobs",response_model=ResultVO[list[JobVO]])
    def list_jobs(project_id: str):
        repository.project(project_id)
        return dict(data=[jobs.read(v["id"]) for v in repository.jobs(project_id)[:30]])

    @app.get("/api/jobs/{job_id}",response_model=ResultVO[JobVO])
    def get_job(job_id: str):
        return dict(data=jobs.read(job_id))

    @app.post("/api/jobs/{job_id}/cancel",response_model=ResultVO[JobVO])
    def cancel(job_id: str):
        return dict(data=jobs.cancel(job_id))

    @app.post("/api/projects/{project_id}/results/{result_id}/verify",response_model=ResultVO[VerifyVO])
    def verify(project_id: str,result_id: str):
        report=read_json(repository.result_dir(project_id,result_id)/"report.json")
        floor=Floor.read(repository.floor_path(project_id,report["revision_id"]))
        if report["case_digest"]!=floor.digest:
            raise ValueError("结果与输入指纹不一致")
        result=Layout.from_dict(report["layout"])
        check=validate(floor,result)
        return dict(data=dict(passed=check["passed"],validation=check,metrics=metrics(floor,result)))

    @app.get("/api/projects/{project_id}/results/{result_id}/export")
    def export(project_id: str,result_id: str):
        project=repository.project(project_id)
        path=projects.export_copy(project_id,result_id)
        return FileResponse(path,media_type="application/dxf",filename=project["name"]+"_布局副本.dxf")

    return app
