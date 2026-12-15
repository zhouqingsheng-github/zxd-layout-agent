"""项目服务：独立导入、几何确认、约束版本和经重新验收的实图参考。"""

from copy import deepcopy
import hashlib
from pathlib import Path
import shutil

from shapely.geometry import Point, Polygon, mapping
from shapely.ops import unary_union

from layout_core.export import dxf, svg
from layout_core.model import Floor, Layout, Room, Rules, parts
from layout_core.validation import metrics, validate
from layout_core.symbols import display_symbol
from .drawing import analyze, display_floor, entity_obstacle
from .source_edit import erasure_guides
from .waste_marks import load_marks
from .storage import atomic_json, new_id, read_json, valid_id


EXAMPLES = {
    "exercise": dict(name="演练", input="演练标准输入.json",
                     report="演练闭环与床位目标对齐复验/01_演练/联合重排结果.json",
                     beds=208, note="同条件实图验证参考；零桥边、零尽端，消防条件待补充"),
    "new-block": dict(name="新块", input="新块已确认开口输入.json",
                      report="新块确认开口保留基线改进结果.json",
                      beds=148, note="A01～A04 已确认可拆；累计180秒求解参考，继续优化剩余空间"),
}


class ProjectService:
    def __init__(self, repository, examples_root=None):
        self.repo = repository
        self.examples_root = Path(examples_root).resolve() if examples_root else None

    def examples(self):
        if self.examples_root is None:
            return []
        return [dict(id=k,name=v["name"],filename=v["name"]+".dxf",beds=v["beds"],note=v["note"])
                for k,v in EXAMPLES.items()
                if (self.examples_root/v["input"]).is_file() and (self.examples_root/v["report"]).is_file()]

    def _idle(self, project):
        if project.get("active_job_id"):
            job=self.repo.job(project["active_job_id"])
            if job["status"] in ("queued","running","unknown"):
                raise ValueError("该项目正在排房，请完成或取消任务后修改")

    def initialize_workspace(self):
        with self.repo.lock:
            projects = self.repo.projects()
            if projects or any((self.repo.root/"projects").glob("*/removed.json")):
                return projects
            return [self.import_example(example["id"]) for example in self.examples()]

    def remove(self, project_id):
        with self.repo.lock:
            folder = self.repo.root/"projects"/valid_id(project_id)
            removed = folder/"removed.json"
            if removed.is_file():
                return
            self._idle(self.repo.project(project_id))
            (folder/"project.json").rename(removed)

    def _write_revision(self, project, revision, floor, scene):
        folder=self.repo.revision_dir(project["id"],revision)
        folder.mkdir(parents=True,exist_ok=True)
        if floor is not None:
            floor=Floor.from_dict(floor.to_dict())
            atomic_json(folder/"floor.json",floor.to_dict())
        scene=dict(scene)
        scene.pop("recognized_floor",None)
        scene.pop("auto_confirmed",None)
        scene.update(project_id=project["id"],revision_id=revision,
                     floor=display_floor(floor) if floor else None)
        atomic_json(folder/"scene.json",scene)

    def import_dxf(self, content, filename):
        filename=Path(filename.replace("\\","/")).name
        if not filename.lower().endswith(".dxf") or not filename[:-4].strip():
            raise ValueError("请选择 DXF 图纸")
        digest=hashlib.sha256(content).hexdigest()
        with self.repo.lock:
            project=self.repo.create_project(filename[:-4],filename,content,digest)
            try:
                scene=analyze(self.repo.project_dir(project["id"])/"源图.dxf")
                floor=scene["recognized_floor"]
                project.update(status="ready" if scene["auto_confirmed"] else "needs_review",
                               unit_confirmed=scene["frame"]["unit_confirmed"],
                               geometry_confirmed=scene["auto_confirmed"],
                               findings=scene["findings"])
                self._write_revision(project,project["revision_id"],floor,scene)
                self.repo.save_project(project)
            except Exception:
                shutil.rmtree(self.repo.project_dir(project["id"]))
                raise
        return project

    def _portable_floor(self, raw, project, revision, rules=None, *, edited_base=None):
        """复制已授权的标准输入，路径变更单独记账，不伪造原基准指纹。"""
        value=deepcopy(raw)
        value["source"]["path"]=str(self.repo.project_dir(project["id"])/"源图.dxf")
        if rules is not None:
            value["rules"]=rules
        approval=value.get("provenance",{}).get("demolition")
        if approval:
            base=edited_base if edited_base is not None else read_json(approval["base_input"])
            base["source"]=deepcopy(value["source"])
            if rules is not None:
                base["rules"]=rules
            base_floor=Floor.from_dict(base)
            base_path=self.repo.revision_dir(project["id"],revision)/"protected-base.json"
            atomic_json(base_path,base_floor.to_dict())
            approval["base_input"]=str(base_path)
            approval["base_case_digest"]=base_floor.digest
        return Floor.from_dict(value)

    def import_example(self, key):
        if self.examples_root is None or key not in EXAMPLES:
            raise FileNotFoundError("实图参考不存在")
        example=EXAMPLES[key]
        with self.repo.lock:
            existing=next((p for p in self.repo.projects() if p.get("reference_key")==key),None)
            if existing:
                return existing
            input_path=self.examples_root/example["input"]
            report_path=self.examples_root/example["report"]
            original=Floor.read(input_path)
            report=read_json(report_path)
            if report.get("case_digest")!=original.digest:
                raise ValueError("实图参考结果与输入指纹不一致")
            content=Path(original.source["path"]).read_bytes()
            if hashlib.sha256(content).hexdigest()!=original.source["sha256"]:
                raise ValueError("实图参考源文件已发生变化")
            project=self.repo.create_project(example["name"],example["name"]+".dxf",content,
                                             original.source["sha256"])
            try:
                revision=project["revision_id"]
                floor=self._portable_floor(original.to_dict(),project,revision)
                layout=Layout.from_dict(report["layout"])
                check=validate(floor,layout)
                actual=metrics(floor,layout)
                if not check["passed"] or actual["beds"]!=example["beds"]:
                    raise ValueError("实图参考未通过当前独立几何复核")
                scene=analyze(self.repo.project_dir(project["id"])/"源图.dxf",floor)
                scene["findings"]=["参考输入已确认边界与保护对象；实际安全出口、适用消防规则和公共配套待补充"]
                self._write_revision(project,revision,floor,scene)
                ident=new_id()
                target=self.repo.result_dir(project["id"],ident,create=True)
                adapted=dict(report,case_digest=floor.digest,metrics=actual,validation=check,
                             project_id=project["id"],revision_id=revision,reference=True,
                             reference_evidence=dict(original_case_digest=original.digest,
                               original_report_sha256=hashlib.sha256(report_path.read_bytes()).hexdigest(),
                               note=example["note"],revalidated=True))
                svg(floor,layout,target/"report.svg")
                adapted["dxf_roundtrip"]=dxf(floor,layout,target/"report.dxf")
                atomic_json(target/"report.json",adapted)
                project.update(status="ready",unit_confirmed=True,geometry_confirmed=True,
                               findings=scene["findings"],known_exits=len(floor.exits),
                               latest_result_id=ident,has_layout=True,reference=True,reference_key=key)
                self.repo.save_project(project)
            except Exception:
                shutil.rmtree(self.repo.project_dir(project["id"]))
                raise
        return project

    def scene(self, project_id, revision_id=None):
        project=self.repo.project(project_id)
        revision=revision_id or project["revision_id"]
        value=read_json(self.repo.scene_path(project_id,revision))
        if value.get("floor") is not None:
            floor=Floor.read(self.repo.floor_path(project_id,revision))
            value["floor"].setdefault("exit_markers",floor.exit_markers)
            value["floor"].setdefault("available_m2",floor.available.area)
            value["floor"]["erasure_guides"]=erasure_guides(floor,value["entities"])
        return value

    def review(self, project_id, request):
        with self.repo.lock:
            project=self.repo.project(project_id)
            self._idle(project)
            if project["revision_id"]!=request.revision_id:
                raise ValueError("图纸版本已变化，请刷新后确认")
            previous=self.scene(project_id)
            source=self.repo.project_dir(project_id)/"源图.dxf"
            scale=request.millimeters_per_unit or (previous["frame"]["millimeters_per_unit"]
                    if previous["frame"]["unit_confirmed"] else None)
            if scale is None:
                raise ValueError("请确认图纸单位")
            if (previous.get("floor") or {}).get("demolition"):
                raise ValueError("已确认拆改的项目保持原边界；新增非承重隔墙开口请使用画布上的拆隔墙工具")
            scene=analyze(source,millimeters_per_unit=scale,origin=previous["frame"]["origin"])
            ox,oy=scene["frame"]["origin"]
            def coordinates(points):
                return [((p.x-ox)*scale/1000,(p.y-oy)*scale/1000) for p in points]
            if request.boundary_source:
                boundary=Polygon(coordinates(request.boundary_source))
            elif previous.get("floor"):
                # 单位变更时重新按新单位解析，禁止保留旧尺度的几何。
                recognized=scene.get("recognized_floor")
                if recognized is None:
                    raise ValueError("请重新指定可排房边界")
                boundary=recognized.boundary
            else:
                raise ValueError("请选择候选边界或在画布上标出范围")
            if not boundary.is_valid or boundary.is_empty or boundary.area<4:
                raise ValueError("可排房边界必须闭合、不自交且面积至少4平方米")
            fixed,columns=[],[]
            for entity in scene["entities"]:
                role=entity["role"]
                obstacle=entity_obstacle(entity,strict=True)
                if obstacle is None:
                    continue
                (columns if role=="column" else fixed).append(obstacle)
            exclusions=[]
            for points in request.exclusions_source or []:
                polygon=Polygon(coordinates(points))
                if not polygon.is_valid or polygon.is_empty or polygon.difference(boundary).area>1e-6:
                    raise ValueError("禁区须为边界内的有效闭合范围")
                fixed.append(polygon)
                exclusions.append(mapping(polygon))
            exits=coordinates(request.exits_source) if request.exits_source is not None else []
            if any(not boundary.buffer(.05).covers(Point(xy)) for xy in exits):
                raise ValueError("出口位置超出图纸边界")
            masks=[unary_union(parts(unary_union(v).intersection(boundary))) for v in (fixed,columns)]
            floor=Floor(project["name"],boundary,*masks,Polygon(),Rules(),
                        source=dict(path=str(source),sha256=project["source_sha256"],scale=scale,origin=[ox,oy]),
                        exits=[list(xy) for xy in exits],provenance=dict(
                            extraction="独立 DXF 解析，用户确认边界、单位及保护对象",
                            exclusions=exclusions,
                            confirmed_at_revision=project["revision_id"],
                            unverified=["适用消防规则及实际疏散距离","公共配套需求"]))
            revision=new_id()
            self._write_revision(project,revision,floor,scene)
            project.update(revision_id=revision,status="ready",unit_confirmed=True,geometry_confirmed=True,
                           known_exits=len(exits),findings=scene["findings"],latest_result_id=None,
                           has_layout=False,reference=False)
            self.repo.save_project(project)
        return project

    def update_rules(self, project_id, request):
        with self.repo.lock:
            project=self.repo.project(project_id)
            self._idle(project)
            if project["revision_id"]!=request.revision_id:
                raise ValueError("图纸版本已变化，请刷新后修改")
            old=Floor.read(self.repo.floor_path(project_id,project["revision_id"]))
            rules=request.rules.model_dump()
            Rules(**rules)
            if old.to_dict()["rules"]==rules:
                return project
            revision=new_id()
            floor=self._portable_floor(old.to_dict(),project,revision,rules)
            self._write_revision(project,revision,floor,self.scene(project_id))
            project.update(revision_id=revision,latest_result_id=None,has_layout=False,reference=False)
            self.repo.save_project(project)
        return project

    def layout(self, project_id, result_id=None):
        project=self.repo.project(project_id)
        ident=result_id or project["latest_result_id"]
        if ident is None:
            raise FileNotFoundError("项目尚无完整方案")
        report=read_json(self.repo.result_dir(project_id,ident)/"report.json")
        rooms=[]
        for room in report["layout"]["rooms"]:
            parsed=Room.from_dict(room)
            rooms.append(dict(room,bed_symbols=[display_symbol(bed,parsed.net) for bed in parsed.beds]))
        return dict(project_id=project_id,revision_id=report["revision_id"],result_id=ident,
                    waste_marks=load_marks(self.repo,project_id,ident),
                    reference=report.get("reference",False),metrics=report["metrics"],
                    validation=report["validation"],layout=dict(rooms=rooms,
                        corridor=report["layout"]["corridor"],centerlines=report["layout"]["centerlines"]),
                    seconds=report["elapsed_seconds"],budget_seconds=report["budget_seconds"],
                    case_digest=report["case_digest"])

    def export_copy(self, project_id, result_id):
        directory=self.repo.result_dir(project_id,result_id)
        report_path=directory/"report.json"
        report=read_json(report_path)
        floor=Floor.read(self.repo.floor_path(project_id,report["revision_id"]))
        if report["case_digest"]!=floor.digest or not report["validation"]["passed"]:
            raise ValueError("该方案与当前保存版本不符或尚未通过几何核验")
        presentation=directory/"presentation.json"
        expected=hashlib.sha256(report_path.read_bytes()).hexdigest()
        target=directory/"presentation.dxf"
        with self.repo.lock:
            previous=read_json(presentation) if presentation.is_file() else {}
            if previous.get("version")!=4 or previous.get("report_sha256")!=expected or not target.is_file():
                result=dxf(floor,Layout.from_dict(report["layout"]),target)
                atomic_json(presentation,dict(version=4,report_sha256=expected,roundtrip=result))
        return target

    def unused_regions(self, project_id):
        project=self.repo.project(project_id)
        floor=Floor.read(self.repo.floor_path(project_id,project["revision_id"]))
        unused=floor.available
        if project["latest_result_id"]:
            report=read_json(self.repo.result_dir(project_id,project["latest_result_id"])/"report.json")
            if report["case_digest"]!=floor.digest:
                raise ValueError("方案与当前图纸版本不一致")
            layout=Layout.from_dict(report["layout"])
            unused=unused.difference(unary_union([layout.corridor]+[r.envelope for r in layout.rooms]))
        polygons=sorted(parts(unused),key=lambda p:-p.area)
        return [dict(id=f"R{i+1:03d}",area_m2=p.area,bounds=list(p.bounds),geometry=mapping(p),
                     note="待搜索空间；面积不代表可直接放入床位" if p.area>=floor.rules.area_per_bed
                          else "小于单床最低净面积") for i,p in enumerate(polygons) if p.area>1e-6]
